"""Minimal stdlib HTTPS client for the Famulor API v1."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

DEFAULT_BASE_URL = "https://app.famulor.io/api/v1"
USER_AGENT = "hermes-plugin-famulor/0.1.0 (+https://github.com/Famulor-SI/hermes-plugin-famulor)"
DEFAULT_TIMEOUT = 30.0
MAX_RESPONSE_BYTES = 5 * 1024 * 1024

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_FORBIDDEN_HOSTS = frozenset({"app.famulor.de"})
# Responses the server definitely rejected: nothing was created or changed.
_CERTAIN_FAILURE_STATUS = frozenset({400, 401, 402, 403, 404, 409, 422})

Transport = Callable[
    [str, str, Mapping[str, str], "bytes | None", float],
    "tuple[int, bytes]",
]


class FamulorError(Exception):
    """Base error. Messages never contain the API key."""


class FamulorAPIError(FamulorError):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(f"Famulor API returned HTTP {status}: {message}")


class FamulorWriteUncertainError(FamulorError):
    """A write request may have reached Famulor; retrying could duplicate it."""

    def __init__(self, operation: str, cause: str) -> None:
        self.operation = operation
        super().__init__(
            f"Famulor {operation} may have succeeded ({cause}); check before retrying"
        )


def normalize_base_url(value: str | None) -> str:
    """Validate an optional whitelabel base URL and return the /api/v1 root.

    Only HTTPS hosts are accepted. The legacy `app.famulor.de` host and the
    internal `/api/user/*` routes are rejected; only API v1 is supported.
    """
    if value is None or not str(value).strip():
        return DEFAULT_BASE_URL
    raw = str(value).strip()
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme != "https":
        raise ValueError("FAMULOR_BASE_URL must use https://")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("FAMULOR_BASE_URL must not contain credentials, query or fragment")
    host = (parsed.hostname or "").lower()
    if not _HOST_RE.fullmatch(host):
        raise ValueError("FAMULOR_BASE_URL must use a DNS host name")
    if host in _FORBIDDEN_HOSTS:
        raise ValueError("app.famulor.de is not supported; use https://app.famulor.io")
    if parsed.port not in (None, 443):
        raise ValueError("FAMULOR_BASE_URL must use the default HTTPS port")
    path = parsed.path.rstrip("/")
    if "/api/user" in path:
        raise ValueError("/api/user/* routes are not supported; only /api/v1")
    if path in ("", "/api/v1"):
        return f"https://{host}/api/v1"
    raise ValueError("FAMULOR_BASE_URL must be an https host or end with /api/v1")


def validate_id(value: object, field: str = "id") -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{field} must be a string id")
    text = str(value).strip()
    if not _ID_RE.fullmatch(text):
        raise ValueError(f"{field} contains invalid characters")
    return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect so credentials never leave the configured origin."""

    def redirect_request(self, *args: Any, **kwargs: Any):
        return None


def _default_transport(method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float):
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES + 1)


class FamulorClient:
    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        *,
        transport: Transport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("FAMULOR_API_KEY is not configured")
        key = api_key.strip()
        if any(ch.isspace() for ch in key) or not key.isprintable():
            raise ValueError("FAMULOR_API_KEY contains invalid characters")
        self._api_key = key
        self.base_url = normalize_base_url(base_url)
        self._transport = transport or _default_transport
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"FamulorClient(base_url={self.base_url!r}, api_key=<redacted>)"

    # -- low level -------------------------------------------------------
    def _headers(self, has_body: bool) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if has_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _url(self, path: str, query: Mapping[str, Any] | None = None) -> str:
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise ValueError("request path must be relative to the Famulor API v1 root")
        url = self.base_url + path
        target = urllib.parse.urlsplit(url)
        base = urllib.parse.urlsplit(self.base_url)
        if (target.scheme, target.netloc) != (base.scheme, base.netloc) or not target.path.startswith(base.path + "/"):
            raise ValueError("request must stay on the configured Famulor API origin")
        if query:
            clean = {}
            for key, value in query.items():
                if value is None or value == "":
                    continue
                if isinstance(value, bool):
                    value = "true" if value else "false"
                clean[key] = value
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        return url

    def request(self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None) -> Any:
        is_write = method != "GET"
        data = None if body is None else json.dumps(body).encode("utf-8")
        url = self._url(path, query)
        try:
            status, raw = self._transport(method, url, self._headers(data is not None), data, self._timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if is_write:
                raise FamulorWriteUncertainError(f"{method} {path}", type(exc).__name__) from None
            raise FamulorError(f"Famulor request failed: {type(exc).__name__}") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise FamulorError("Famulor response too large")
        payload: Any = None
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = None
        if 200 <= status < 300:
            if payload is None and raw:
                raise FamulorError("Famulor returned a non-JSON response")
            return payload
        message = _error_message(payload)
        if is_write and status not in _CERTAIN_FAILURE_STATUS:
            raise FamulorWriteUncertainError(f"{method} {path}", f"HTTP {status}")
        raise FamulorAPIError(status, message)

    # -- account ---------------------------------------------------------
    def get_account(self):
        return self.request("GET", "/me")

    def get_balance(self):
        return self.request("GET", "/balance")

    # -- assistants ------------------------------------------------------
    def list_assistants(self, limit=None, offset=None):
        return self.request("GET", "/assistants", query={"limit": limit, "offset": offset})

    def get_assistant(self, assistant_id):
        return self.request("GET", f"/assistants/{validate_id(assistant_id, 'assistant_id')}")

    def create_assistant(self, fields: Mapping[str, Any]):
        return self.request("POST", "/assistants", body=dict(fields))

    def update_assistant(self, assistant_id, fields: Mapping[str, Any]):
        return self.request("PATCH", f"/assistants/{validate_id(assistant_id, 'assistant_id')}", body=dict(fields))

    # -- calls -----------------------------------------------------------
    def list_calls(self, **filters):
        return self.request("GET", "/calls", query=filters)

    def get_call(self, call_id):
        return self.request("GET", f"/calls/{validate_id(call_id, 'call_id')}")

    def get_call_recording(self, call_id, expires_in=None):
        return self.request(
            "GET", f"/calls/{validate_id(call_id, 'call_id')}/recording", query={"expires_in": expires_in}
        )

    def start_call(self, body: Mapping[str, Any]):
        return self.request("POST", "/calls", body=dict(body))

    # -- campaigns -------------------------------------------------------
    def list_campaigns(self, status=None, limit=None, offset=None):
        return self.request("GET", "/campaigns", query={"status": status, "limit": limit, "offset": offset})

    def get_campaign(self, campaign_id):
        return self.request("GET", f"/campaigns/{validate_id(campaign_id, 'campaign_id')}")

    def list_campaign_leads(self, campaign_id, status=None, limit=None, offset=None):
        return self.request(
            "GET",
            f"/campaigns/{validate_id(campaign_id, 'campaign_id')}/leads",
            query={"status": status, "limit": limit, "offset": offset},
        )

    def add_campaign_lead(self, campaign_id, lead: Mapping[str, Any]):
        return self.request("POST", f"/campaigns/{validate_id(campaign_id, 'campaign_id')}/leads", body=dict(lead))

    # -- phone numbers / knowledge bases ---------------------------------
    def list_phone_numbers(self, **filters):
        return self.request("GET", "/phone-numbers", query=filters)

    def list_knowledge_bases(self, limit=None, offset=None):
        return self.request("GET", "/knowledge-bases", query={"limit": limit, "offset": offset})

    def get_knowledge_base(self, knowledge_base_id):
        return self.request("GET", f"/knowledge-bases/{validate_id(knowledge_base_id, 'knowledge_base_id')}")

    # -- webhooks --------------------------------------------------------
    def list_webhooks(self, limit=None, offset=None):
        return self.request("GET", "/webhooks", query={"limit": limit, "offset": offset})

    def create_webhook(self, url: str, events: list[str], secret: str):
        return self.request("POST", "/webhooks", body={"url": url, "events": list(events), "secret": secret})

    def delete_webhook(self, webhook_id):
        return self.request("DELETE", f"/webhooks/{validate_id(webhook_id, 'webhook_id')}")


def _error_message(payload: Any) -> str:
    if isinstance(payload, dict):
        for key in ("message", "error", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value[:300]
            if isinstance(value, dict) and isinstance(value.get("message"), str):
                return value["message"][:300]
    return "request failed"
