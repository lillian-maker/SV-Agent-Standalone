from app.domain.providers.credentials import ProviderKey
from app.domain.providers.model_routes import JsonMode, model_route


def test_script_route_prefers_vod_quality_then_falls_back() -> None:
    route = model_route("script.generate")

    assert [candidate.provider_key for candidate in route.candidates] == [
        ProviderKey.VOD,
        ProviderKey.TOKENHUB,
    ]
    assert [candidate.model for candidate in route.candidates] == [
        "gpt-5.5",
        "deepseek-v4.1-flash",
    ]
    assert all(candidate.json_mode is JsonMode.STRICT for candidate in route.candidates)
    assert all(candidate.max_tokens == 2500 for candidate in route.candidates)
    assert all(candidate.temperature == 0.0 for candidate in route.candidates)
