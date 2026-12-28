"""The calls to Bindable. Transport only: Bindable decides everything.

The tool never sends a password, a one-time code or an acceptance. It sends
a session token it got from a browser sign-in, an agent's public key, and the
records a person asks it to verify.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from ._version import __version__
from .errors import NotSignedIn, Refused, Unreachable

DEFAULT_API = "https://api.bindable-ai.com"
HOSTED_MCP_GATE = "https://mcp.bindable-ai.com/mcp"


def path(template: str, *parts: str) -> str:
    """A path with each part escaped, since an Agent ID is a DID with colons."""
    return template.format(*(quote(p, safe="") for p in parts))


class Api:
    def __init__(
        self,
        base_url: str,
        *,
        session: str | None = None,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.api_key = api_key
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": f"bindable/{__version__}", "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def call(
        self,
        method: str,
        url: str,
        *,
        body: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
        signed_in: bool = True,
        session_only: bool = False,
        idempotent: bool = False,
        missing_is_none: bool = False,
    ) -> dict[str, Any] | None:
        """One call. Returns the JSON answer; a refusal raises ``Refused``.

        ``signed_in`` sends the session, or else the developer API key, and
        fails first when there is neither. ``session_only`` never sends the key.
        ``idempotent`` sends a fresh ``Idempotency-Key``. ``missing_is_none``
        turns a 404 into ``None``, for a thing that may not exist yet.
        """
        headers: dict[str, str] = {}
        if signed_in:
            token = self.session or (None if session_only else self.api_key)
            if not token:
                raise NotSignedIn()
            headers["Authorization"] = f"Bearer {token}"
        if idempotent:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        try:
            response = self._client.request(
                method, url, json=dict(body) if body is not None else None,
                params=params, headers=headers,
            )
        except httpx.HTTPError as failed:
            raise Unreachable(
                f"Could not reach Bindable at {self.base_url} ({type(failed).__name__})."
            ) from None
        if response.status_code == 404 and missing_is_none:
            return None
        if response.status_code >= 400:
            raise _refusal(response, signed_in and bool(self.session))
        if response.status_code == 204 or not response.content:
            return {}
        try:
            answer = response.json()
        except ValueError:
            raise Refused(
                f"Bindable answered {method} {url} with something that is not JSON.",
                code="not_json", status=response.status_code,
            ) from None
        return answer if isinstance(answer, dict) else {"items": answer}


def _refusal(response: httpx.Response, signed_in: bool) -> Exception:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if isinstance(body, dict) and isinstance(body.get("detail"), dict):
        body = body["detail"]
    if not isinstance(body, dict):
        body = {}
    code = str(body.get("code") or f"http_{response.status_code}")
    message = str(
        body.get("message") or f"Bindable refused the call (HTTP {response.status_code})."
    )
    request_id = body.get("request_id")
    if signed_in and response.status_code == 401:
        return NotSignedIn(
            f"{message} The session on this machine is no longer accepted. "
            "Run: bindable auth login"
        )
    return Refused(message, code=code, status=response.status_code,
                   request_id=str(request_id) if request_id else None,
                   retry_after=_retry_after(response))


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds to wait, from a ``Retry-After`` header given in seconds."""
    value = response.headers.get("Retry-After", "").strip()
    try:
        return max(0.0, float(value)) if value else None
    except ValueError:
        return None
