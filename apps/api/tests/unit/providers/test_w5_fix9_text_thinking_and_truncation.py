"""W5-FIX9 unit tests: thinking parameter routing and truncated/empty text classification."""

from __future__ import annotations

import ast
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.adapters.providers.fallback_text import FallbackTextProvider
from app.adapters.providers.openai_compatible import OpenAICompatibleScriptProvider
from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    VideoProjectStepExecutor,
)
from app.domain.providers.credentials import ProviderKey
from app.domain.providers.model_routes import model_route
from app.domain.scripts.patterns import compile_pattern
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.ports.script_provider import (
    ProviderOutputInvalid,
    ScriptGenerationRequest,
    SupportedFact,
)
from app.ports.text_provider import (
    TextGenerationRequest,
    TextGenerationResult,
    TextOutputInvalid,
    TextOutputTruncated,
)
from tests.unit.video.test_m3_1_budget_and_outcomes import _TrackingJournal
from tests.unit.video.test_video_project_executor import (
    FakeAssembler,
    FakeIntake,
    FakeProbe,
    FakeVideoProvider,
)


def _text_request(*, model: str = "deepseek-v4.1-flash") -> TextGenerationRequest:
    return TextGenerationRequest(
        model=model,
        system_prompt="Return JSON.",
        user_prompt="Write a script.",
        json_schema={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
            "additionalProperties": False,
        },
        max_tokens=2500,
    )


def _script_request() -> ScriptGenerationRequest:
    return ScriptGenerationRequest(
        snapshot_id=UUID("00000000-0000-0000-0000-000000000020"),
        title="Thermal Bottle",
        facts=[
            SupportedFact(
                id=UUID("00000000-0000-0000-0000-000000000021"),
                claim="12小时长效保温保冷",
                claim_type="feature",
            )
        ],
        excluded_facts=[],
        target_duration_seconds=15,
        language="zh-CN",
        audience="commuters",
        pattern_definition=compile_pattern("problem_solution", duration_seconds=15, language="zh-CN"),
    )


def test_model_routes_default_thinking_disabled_for_tokenhub_deepseek_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REM_TOKENHUB_TEXT_MODEL", raising=False)
    monkeypatch.delenv("REM_TOKENHUB_MODEL", raising=False)

    for role in ("text.generate", "script.generate"):
        route = model_route(role)
        vod_candidate, tokenhub_candidate = route.candidates
        assert vod_candidate.provider_key is ProviderKey.VOD
        assert vod_candidate.thinking is None
        assert tokenhub_candidate.provider_key is ProviderKey.TOKENHUB
        assert tokenhub_candidate.model == "deepseek-v4.1-flash"
        assert tokenhub_candidate.thinking == "disabled"

    # Versioned deepseek-v4.1-flash-* override preserves disabled.
    dated = model_route(
        "text.generate",
        environment={"REM_TOKENHUB_TEXT_MODEL": "deepseek-v4.1-flash-1214"},
    )
    assert dated.candidates[1].thinking == "disabled"

    # Non-deepseek models may reject thinking=disabled with HTTP 400 -> omit (None).
    other = model_route(
        "text.generate",
        environment={"REM_TOKENHUB_TEXT_MODEL": "glm-5.2"},
    )
    assert other.candidates[1].thinking is None


async def test_tokenhub_text_sends_thinking_disabled_when_configured_and_omits_when_none() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": '{"summary":"ok"}'}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    p_disabled = TokenHubTextProvider(
        client=client,
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
        thinking="disabled",
    )
    await p_disabled.generate(_text_request())
    assert bodies[-1]["thinking"] == {"type": "disabled"}

    p_none = TokenHubTextProvider(
        client=client,
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )
    await p_none.generate(_text_request())
    assert "thinking" not in bodies[-1]

    p_enabled = TokenHubTextProvider(
        client=client,
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
        thinking="enabled",
    )
    await p_enabled.generate(_text_request())
    assert bodies[-1]["thinking"] == {"type": "enabled"}

    with pytest.raises(ValueError, match="thinking"):
        TokenHubTextProvider(
            client=client,
            base_url="https://tokenhub.example/v1",
            api_key="test-secret",
            thinking="auto",  # type: ignore[arg-type]
        )


async def test_openai_compatible_script_provider_thinking_optional() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "not-json"}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    p_disabled = OpenAICompatibleScriptProvider(
        client=client,
        base_url="https://tokenhub.example/v1",
        model="deepseek-v4.1-flash",
        api_key="test-secret",
        thinking="disabled",
    )
    with pytest.raises(ProviderOutputInvalid):
        await p_disabled.generate(_script_request())
    assert bodies[0]["thinking"] == {"type": "disabled"}

    p_none = OpenAICompatibleScriptProvider(
        client=client,
        base_url="https://vod.example/v1",
        model="gpt-5.5",
        api_key="test-secret",
    )
    with pytest.raises(ProviderOutputInvalid):
        await p_none.generate(_script_request())
    assert "thinking" not in bodies[-1]


def test_worker_tasks_passes_thinking_to_text_and_script_providers() -> None:
    tasks_path = Path(__file__).resolve().parents[3] / "app" / "worker" / "tasks.py"
    tree = ast.parse(tasks_path.read_text(encoding="utf-8"))
    found_text = False
    found_script = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            kw_names = {kw.arg for kw in node.keywords}
            if node.func.id == "TokenHubTextProvider":
                assert "thinking" in kw_names
                found_text = True
            elif node.func.id == "OpenAICompatibleScriptProvider":
                assert "thinking" in kw_names
                found_script = True
    assert found_text is True
    assert found_script is True


async def test_tokenhub_text_finish_reason_length_with_empty_content_raises_truncated_accepted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    usage = {
        "prompt_tokens": 1422,
        "completion_tokens": 2500,
        "total_tokens": 3922,
        "completion_tokens_details": {"reasoning_tokens": 2500},
    }
    provider = TokenHubTextProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {
                                    "content": "",
                                    "reasoning_content": "SECRET_REASONING_EMPTY",
                                },
                            }
                        ],
                        "usage": usage,
                    },
                )
            )
        ),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TextOutputTruncated) as exc_info:
        await provider.generate(_text_request())

    err = exc_info.value
    assert isinstance(err, TextOutputInvalid)
    assert err.submit_outcome == "accepted"
    assert err.allow_fallback is False
    assert err.finish_reason == "length"
    assert err.usage == usage
    assert err.reason == "truncated"
    assert "SECRET_REASONING_EMPTY" not in caplog.text
    error_logs = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert error_logs
    rec = error_logs[-1]
    assert getattr(rec, "finish_reason", None) == "length"
    assert getattr(rec, "prompt_tokens", None) == 1422
    assert getattr(rec, "completion_tokens", None) == 2500
    assert getattr(rec, "reasoning_tokens", None) == 2500


async def test_tokenhub_text_finish_reason_length_with_partial_content_raises_truncated_accepted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    usage = {
        "prompt_tokens": 1393,
        "completion_tokens": 2500,
        "total_tokens": 3893,
        "completion_tokens_details": {"reasoning_tokens": 2094},
    }
    provider = TokenHubTextProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {
                                    "content": '{"items":["SECRET_BODY_DO_NOT_LOG',
                                    "reasoning_content": "SECRET_REASONING_DO_NOT_LOG",
                                },
                            }
                        ],
                        "usage": usage,
                    },
                )
            )
        ),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TextOutputTruncated) as exc_info:
        await provider.generate(_text_request())

    err = exc_info.value
    assert err.submit_outcome == "accepted"
    assert err.allow_fallback is False
    assert err.finish_reason == "length"
    assert err.usage == usage
    assert "SECRET_BODY_DO_NOT_LOG" not in caplog.text
    assert "SECRET_REASONING_DO_NOT_LOG" not in caplog.text
    error_logs = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert error_logs
    rec = error_logs[-1]
    assert getattr(rec, "finish_reason", None) == "length"
    assert getattr(rec, "prompt_tokens", None) == 1393
    assert getattr(rec, "completion_tokens", None) == 2500
    assert getattr(rec, "reasoning_tokens", None) == 2094


async def test_tokenhub_text_parseable_200_empty_content_stop_is_accepted_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    usage = {"prompt_tokens": 500, "completion_tokens": 12}
    provider = TokenHubTextProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"content": ""},
                            }
                        ],
                        "usage": usage,
                    },
                )
            )
        ),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TextOutputInvalid) as exc_info:
        await provider.generate(_text_request())

    err = exc_info.value
    assert not isinstance(err, TextOutputTruncated)
    assert err.submit_outcome == "accepted"
    assert err.allow_fallback is False
    assert err.reason == "empty_content"
    assert err.usage == usage
    error_logs = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert error_logs
    assert getattr(error_logs[-1], "prompt_tokens", None) == 500
    assert getattr(error_logs[-1], "completion_tokens", None) == 12


@pytest.mark.parametrize(
    "response_factory",
    [
        lambda: httpx.Response(200, text="<html>bad gateway</html>"),
        lambda: httpx.Response(200, json={}),
    ],
)
async def test_tokenhub_text_unparseable_200_body_remains_unknown(
    response_factory: Any,
) -> None:
    provider = TokenHubTextProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: response_factory())),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )

    with pytest.raises(TextOutputInvalid) as exc_info:
        await provider.generate(_text_request())

    err = exc_info.value
    assert err.submit_outcome == "unknown"
    assert err.reason == "unusable_response"


async def test_fallback_text_does_not_fallback_on_accepted_truncation() -> None:
    backup_calls: list[str] = []

    class _TruncatedProvider:
        async def generate(self, _request: TextGenerationRequest) -> TextGenerationResult:
            raise TextOutputTruncated(
                "truncated",
                allow_fallback=False,
                submit_outcome="accepted",
                finish_reason="length",
            )

    class _BackupProvider:
        async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
            backup_calls.append(request.model)
            return TextGenerationResult(model=request.model, content='{"summary":"ok"}')

    fallback = FallbackTextProvider(
        [(_TruncatedProvider(), "deepseek-v4.1-flash"), (_BackupProvider(), "backup-model")]
    )
    with pytest.raises(TextOutputTruncated):
        await fallback.generate(_text_request())
    assert backup_calls == []


async def test_executor_text_truncated_empty_content_settles_without_freezing_and_maps_step_output_invalid(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    usage = {
        "prompt_tokens": 1422,
        "completion_tokens": 2500,
        "total_tokens": 3922,
        "completion_tokens_details": {"reasoning_tokens": 2500},
    }
    text_provider = TokenHubTextProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {"content": ""},
                            }
                        ],
                        "usage": usage,
                    },
                )
            )
        ),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
        thinking="disabled",
    )
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Truncated text",
        brief={"prompt": "test prompt"},
        now=datetime(2027, 1, 1, tzinfo=UTC),
    )
    step = project.current_step
    assert step is not None
    journal = _TrackingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=text_provider,
        video_provider=FakeVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=journal,
        output_root=tmp_path,
    )

    with caplog.at_level(logging.ERROR), pytest.raises(StepExecutionFailed) as exc_info:
        await executor.execute(project, step)

    assert exc_info.value.code == "STEP_OUTPUT_INVALID"
    assert len(journal.failed_after_accept) == 1
    assert journal.failed_after_accept[0]["error_code"] == "STEP_OUTPUT_INVALID"
    assert journal.failed_after_accept[0]["settle_instead_of_release"] is True
    assert journal.credits_settled > 0
    assert journal.credits_released == 0
    assert journal.provider_completed[-1]["status"] == "failed"
    assert journal.provider_completed[-1]["error_code"] == "STEP_OUTPUT_INVALID"
    assert journal.provider_completed[-1]["finish_reason"] == "length"
    assert journal.provider_completed[-1]["units"] == {
        "prompt_tokens": 1422,
        "completion_tokens": 2500,
    }
    error_logs = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert any(
        getattr(rec, "event", None) == "text_step_output_invalid_after_accept"
        and getattr(rec, "finish_reason", None) == "length"
        and getattr(rec, "prompt_tokens", None) == 1422
        and getattr(rec, "completion_tokens", None) == 2500
        and getattr(rec, "reasoning_tokens", None) == 2500
        for rec in error_logs
    )


async def test_executor_text_unparseable_200_remains_text_submit_unreconciled(
    tmp_path: Path,
) -> None:
    text_provider = TokenHubTextProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="not-json"))
        ),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Unparseable 200 text",
        brief={"prompt": "test prompt"},
        now=datetime(2027, 1, 1, tzinfo=UTC),
    )
    step = project.current_step
    assert step is not None
    journal = _TrackingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=text_provider,
        video_provider=FakeVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=journal,
        output_root=tmp_path,
    )

    with pytest.raises(StepBlocked) as exc_info:
        await executor.execute(project, step)

    assert exc_info.value.code == "TEXT_SUBMIT_UNRECONCILED"
    assert journal.credits_settled == 0
    assert journal.credits_released == 0
