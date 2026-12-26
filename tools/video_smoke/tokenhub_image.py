import json
import os
from typing import Any

import httpx
from app.domain.common.product_identity import load_product_identity
from app.ports.image_provider import (
    ImageBudgetExceeded,
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageInputUnsupported,
    ImageOutputInvalid,
    ImageProviderRateLimited,
    ImageProviderUnavailable,
)


class TokenHubImageProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        path: str = "/images/generations",
        user_agent: str | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.path = path
        self.user_agent = (
            user_agent
            or os.environ.get("REM_PROVIDER_USER_AGENT")
            or load_product_identity().default_user_agent("0.1.0")
        )

    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        payload: dict[str, Any] = {
            "model": request.model,
            "prompt": request.prompt,
            "size": request.size,
            "n": request.n,
            "response_format": request.response_format,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        try:
            response = await self.client.post(
                self.base_url + self.path,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": self.user_agent,
                },
                json=payload,
                timeout=httpx.Timeout(180, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise ImageProviderUnavailable("Image request timed out.") from exc
        except httpx.RequestError as exc:
            raise ImageProviderUnavailable("Image request failed.") from exc
        _raise_for_status(response)
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ImageOutputInvalid("Image provider returned non-JSON output.") from exc
        if not isinstance(body, dict):
            raise ImageOutputInvalid("Image provider returned an unexpected payload.")
        raw_items = body.get("data")
        if not isinstance(raw_items, list) or not raw_items:
            raise ImageOutputInvalid("Image provider returned no images.")
        images: list[ImageGenerationItem] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            b64_json = item.get("b64_json")
            url = item.get("url")
            if not isinstance(b64_json, str) and not isinstance(url, str):
                continue
            images.append(
                ImageGenerationItem(
                    b64_json=b64_json if isinstance(b64_json, str) else None,
                    url=url if isinstance(url, str) else None,
                    revised_prompt=item.get("revised_prompt")
                    if isinstance(item.get("revised_prompt"), str)
                    else None,
                )
            )
        if not images:
            raise ImageOutputInvalid("Image provider returned no usable image.")
        usage = body.get("usage")
        return ImageGenerationResult(
            model=request.model,
            images=images,
            usage=usage if isinstance(usage, dict) else None,
        )


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    message = _provider_message(response)
    if response.status_code == 429:
        raise ImageProviderRateLimited(message)
    if response.status_code == 402:
        raise ImageBudgetExceeded(message)
    if response.status_code == 400:
        raise ImageInputUnsupported(message)
    if response.status_code in (401, 403):
        raise ImageProviderUnavailable("Image provider authentication failed.")
    raise ImageProviderUnavailable(message)


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"Image provider returned HTTP {response.status_code}."
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str) and message:
                return message[:300]
        for key in ("message", "Msg", "ErrMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value[:300]
    return f"Image provider returned HTTP {response.status_code}."
