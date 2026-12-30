"""HTTP calls to the external security services."""

import httpx

TIMEOUT_SECONDS = 2.0


class ServiceUnavailable(Exception):
    """The service could not be reached or gave an unusable answer."""


async def post_json(url: str, payload: dict[str, str]) -> dict[str, object]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, trust_env=False) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            answer = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ServiceUnavailable(repr(exc)) from exc
    if not isinstance(answer, dict):
        raise ServiceUnavailable("the answer is not a JSON object")
    return answer
