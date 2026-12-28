"""Tool schemas and handlers for the Famulor Hermes plugin."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from .client import FamulorClient, FamulorWriteUncertainError, validate_id

REQUIRES_ENV = ["FAMULOR_API_KEY"]
OPTIONAL_ENV = ["FAMULOR_BASE_URL", "FAMULOR_WEBHOOK_SECRET"]

try:  # pragma: no cover - exercised by the Hermes runtime only
    from agent.secret_scope import get_secret
except Exception:  # noqa: BLE001 - any import failure disables the tools
    get_secret = None  # type: ignore[assignment]


def _secret(name: str) -> str:
    if get_secret is None:
        return ""
    value = get_secret(name, "")
    return value.strip() if isinstance(value, str) else ""


def available() -> bool:
    return bool(_secret("FAMULOR_API_KEY"))


def make_client() -> FamulorClient:
    if get_secret is None:
        raise RuntimeError("Hermes secret scope is not available")
    key = _secret("FAMULOR_API_KEY")
    if not key:
        raise RuntimeError("FAMULOR_API_KEY is not configured")
    return FamulorClient(key, _secret("FAMULOR_BASE_URL") or None)


def _result(call: Callable[[], Any]) -> str:
    try:
        return json.dumps({"success": True, "data": call()}, ensure_ascii=False, default=str)
    except FamulorWriteUncertainError as exc:
        return json.dumps({
            "success": False,
            "state": "write_may_have_succeeded",
            "error": str(exc),
            "error_type": type(exc).__name__,
            "retry_safe": False,
        })
    except Exception as exc:  # noqa: BLE001 - tools must return JSON, never raise
        return json.dumps({"success": False, "error": str(exc), "error_type": type(exc).__name__})


def _int(value: Any, field: str, lo: int, hi: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{field} must be an integer between {lo} and {hi}")
    return value


def _page(args: dict) -> dict:
    return {"limit": _int(args.get("limit"), "limit", 1, 100), "offset": _int(args.get("offset"), "offset", 0, 1_000_000)}


def _str(args: dict, field: str, required: bool = False, limit: int = 200) -> str | None:
    value = args.get(field)
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{field} must be a string of at most {limit} characters")
    return value


def _fields(args: dict) -> dict:
    fields = args.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ValueError("fields must be a non-empty object")
    return fields


# -- handlers ---------------------------------------------------------------
def _h(fn: Callable[[dict], Any]) -> Callable[..., str]:
    def handler(args: dict | None = None, **_: Any) -> str:
        return _result(lambda: fn(args if isinstance(args, dict) else {}))
    handler.__name__ = fn.__name__
    return handler


def _calls_filters(a: dict) -> dict:
    filters = {k: _str(a, k) for k in ("assistant_id", "campaign_id", "status", "direction", "sort", "from", "to", "sentiment", "q")}
    if a.get("success") is not None:
        if not isinstance(a["success"], bool):
            raise ValueError("success must be a boolean")
        filters["success"] = a["success"]
    filters.update(_page(a))
    return filters


def _phone_filters(a: dict) -> dict:
    filters = {k: _str(a, k) for k in ("assistant_id", "status", "country")}
    filters.update(_page(a))
    return filters


def _start_call(a: dict):
    body: dict[str, Any] = {
        "assistant_id": validate_id(_str(a, "assistant_id", True), "assistant_id"),
        "to_number": _str(a, "to_number", True, 32),
    }
    if a.get("phone_number_id"):
        body["phone_number_id"] = validate_id(a["phone_number_id"], "phone_number_id")
    for key in ("variables", "lead"):
        if a.get(key) is not None:
            if not isinstance(a[key], dict):
                raise ValueError(f"{key} must be an object")
            body[key] = a[key]
    if a.get("wait_for_capacity") is not None:
        body["wait_for_capacity"] = bool(a["wait_for_capacity"])
    return make_client().start_call(body)


def _add_lead(a: dict):
    lead = {k: a[k] for k in ("phone", "email", "name", "custom_fields") if a.get(k) is not None}
    if not lead.get("phone") and not lead.get("email"):
        raise ValueError("phone or email is required")
    if "custom_fields" in lead and not isinstance(lead["custom_fields"], dict):
        raise ValueError("custom_fields must be an object")
    return make_client().add_campaign_lead(a.get("campaign_id"), lead)


def _create_webhook(a: dict):
    url = _str(a, "url", True, 2048)
    if not url.startswith("https://"):
        raise ValueError("url must be an https:// URL")
    events = a.get("events")
    if not isinstance(events, list) or not events or not all(e in WEBHOOK_EVENTS for e in events):
        raise ValueError("events must be a non-empty list of: " + ", ".join(WEBHOOK_EVENTS))
    if "secret" in a:
        raise ValueError("secret is not a tool argument; configure FAMULOR_WEBHOOK_SECRET in the Hermes profile")
    secret = _secret("FAMULOR_WEBHOOK_SECRET")
    if not 16 <= len(secret) <= 256:
        raise ValueError("FAMULOR_WEBHOOK_SECRET must be configured in the Hermes profile (16-256 characters)")
    result = make_client().create_webhook(url, events, secret)
    return _redact_secret(result, secret)


def _redact_secret(value: Any, secret: str) -> Any:
    if isinstance(value, dict):
        return {_redact_secret(k, secret): _redact_secret(v, secret) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_secret(v, secret) for v in value]
    if isinstance(value, str):
        return value.replace(secret, "[redacted]")
    return value


WEBHOOK_EVENTS = [
    "call.completed", "conversation.ended", "booking.created", "booking.requested",
    "booking.rejected", "booking.cancelled", "booking.rescheduled", "loop.call.completed",
]

_HANDLERS: dict[str, Callable[[dict], Any]] = {
    "famulor_get_account": lambda a: make_client().get_account(),
    "famulor_get_balance": lambda a: make_client().get_balance(),
    "famulor_list_assistants": lambda a: make_client().list_assistants(**_page(a)),
    "famulor_get_assistant": lambda a: make_client().get_assistant(a.get("assistant_id")),
    "famulor_list_calls": lambda a: make_client().list_calls(**_calls_filters(a)),
    "famulor_get_call": lambda a: make_client().get_call(a.get("call_id")),
    "famulor_get_call_recording": lambda a: make_client().get_call_recording(
        a.get("call_id"), _int(a.get("expires_in"), "expires_in", 60, 86400)),
    "famulor_list_campaigns": lambda a: make_client().list_campaigns(status=_str(a, "status"), **_page(a)),
    "famulor_get_campaign": lambda a: make_client().get_campaign(a.get("campaign_id")),
    "famulor_list_campaign_leads": lambda a: make_client().list_campaign_leads(
        a.get("campaign_id"), status=_str(a, "status"), **_page(a)),
    "famulor_list_phone_numbers": lambda a: make_client().list_phone_numbers(**_phone_filters(a)),
    "famulor_list_knowledge_bases": lambda a: make_client().list_knowledge_bases(**_page(a)),
    "famulor_get_knowledge_base": lambda a: make_client().get_knowledge_base(a.get("knowledge_base_id")),
    "famulor_list_webhooks": lambda a: make_client().list_webhooks(**_page(a)),
    "famulor_create_assistant": lambda a: make_client().create_assistant(_fields(a)),
    "famulor_update_assistant": lambda a: make_client().update_assistant(a.get("assistant_id"), _fields(a)),
    "famulor_start_call": _start_call,
    "famulor_add_campaign_lead": _add_lead,
    "famulor_create_webhook": _create_webhook,
    "famulor_delete_webhook": lambda a: make_client().delete_webhook(a.get("webhook_id")),
}


# -- schemas ----------------------------------------------------------------
_PAGE_PROPS = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Page size (1-100)."},
    "offset": {"type": "integer", "minimum": 0, "description": "Number of items to skip."},
}
_APPROVAL = " Hermes requires human approval before execution."


def _id(desc: str) -> dict:
    return {"type": "string", "description": desc}


def _schema(name: str, description: str, properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
            "additionalProperties": False,
        },
    }


SCHEMAS: list[dict] = [
    _schema("famulor_get_account", "Get the current Famulor API credential, tenant, plan and limits (GET /me)."),
    _schema("famulor_get_balance", "Get the Famulor account balance: minutes, credits, currency (GET /balance)."),
    _schema("famulor_list_assistants", "List Famulor voice/chat AI assistants.", dict(_PAGE_PROPS)),
    _schema("famulor_get_assistant", "Get one Famulor assistant with its full configuration.",
            {"assistant_id": _id("Assistant ID.")}, ["assistant_id"]),
    _schema("famulor_list_calls", "List call history with optional filters (assistant, campaign, status, direction, date range, sentiment, success, free-text q).", {
        "assistant_id": _id("Filter by assistant ID."),
        "campaign_id": _id("Filter by campaign ID."),
        "status": {"type": "string", "description": "Call status filter."},
        "direction": {"type": "string", "description": "inbound or outbound."},
        "sort": {"type": "string", "description": "Sort order, as supported by the API."},
        "from": {"type": "string", "description": "Start date/time (ISO 8601)."},
        "to": {"type": "string", "description": "End date/time (ISO 8601)."},
        "sentiment": {"type": "string", "description": "Sentiment filter."},
        "success": {"type": "boolean", "description": "Only successful/unsuccessful calls."},
        "q": {"type": "string", "description": "Free-text search."},
        **_PAGE_PROPS,
    }),
    _schema("famulor_get_call", "Get one call including transcript, summary, analysis and evaluation.",
            {"call_id": _id("Call ID.")}, ["call_id"]),
    _schema("famulor_get_call_recording", "Get a short-lived signed URL for a call recording.",
            {"call_id": _id("Call ID."), "expires_in": {"type": "integer", "minimum": 60, "maximum": 86400, "description": "URL lifetime in seconds."}},
            ["call_id"]),
    _schema("famulor_list_campaigns", "List outbound campaigns.",
            {"status": {"type": "string", "description": "Campaign status filter."}, **_PAGE_PROPS}),
    _schema("famulor_get_campaign", "Get one campaign including total lead count.",
            {"campaign_id": _id("Campaign ID.")}, ["campaign_id"]),
    _schema("famulor_list_campaign_leads", "List the leads of a campaign.",
            {"campaign_id": _id("Campaign ID."), "status": {"type": "string", "description": "Lead status filter."}, **_PAGE_PROPS},
            ["campaign_id"]),
    _schema("famulor_list_phone_numbers", "List the account's phone numbers.", {
        "assistant_id": _id("Filter by assigned assistant."),
        "status": {"type": "string", "description": "Number status filter."},
        "country": {"type": "string", "description": "ISO country code filter."},
        **_PAGE_PROPS,
    }),
    _schema("famulor_list_knowledge_bases", "List knowledge bases.", dict(_PAGE_PROPS)),
    _schema("famulor_get_knowledge_base", "Get one knowledge base.",
            {"knowledge_base_id": _id("Knowledge base ID.")}, ["knowledge_base_id"]),
    _schema("famulor_list_webhooks", "List signed webhook subscriptions.", dict(_PAGE_PROPS)),
    _schema("famulor_create_assistant", "Create a Famulor assistant from Famulor API v1 assistant fields (e.g. name, system_prompt, mode, tts_provider) or a template_id." + _APPROVAL,
            {"fields": {"type": "object", "description": "Request body for POST /assistants."}}, ["fields"]),
    _schema("famulor_update_assistant", "Partially update a Famulor assistant (PATCH)." + _APPROVAL,
            {"assistant_id": _id("Assistant ID."), "fields": {"type": "object", "description": "Fields to change."}},
            ["assistant_id", "fields"]),
    _schema("famulor_start_call", "Start a REAL outbound phone call to a person with a Famulor assistant. Costs credits." + _APPROVAL, {
        "assistant_id": _id("Assistant ID that will talk."),
        "to_number": {"type": "string", "description": "Destination number in E.164 format."},
        "phone_number_id": _id("Caller phone number ID (optional)."),
        "variables": {"type": "object", "description": "Variables injected into the assistant prompt."},
        "lead": {"type": "object", "description": "Optional lead/contact data."},
        "wait_for_capacity": {"type": "boolean", "description": "Queue the call when no capacity is free."},
    }, ["assistant_id", "to_number"]),
    _schema("famulor_add_campaign_lead", "Add a lead to a campaign; a running campaign may call or message it." + _APPROVAL, {
        "campaign_id": _id("Campaign ID."),
        "phone": {"type": "string", "description": "Phone number in E.164 format."},
        "email": {"type": "string", "description": "Email address."},
        "name": {"type": "string", "description": "Lead name."},
        "custom_fields": {"type": "object", "description": "Custom lead fields."},
    }, ["campaign_id"]),
    _schema("famulor_create_webhook", "Create a signed webhook subscription using FAMULOR_WEBHOOK_SECRET from the Hermes profile. Deliveries carry X-Famulor-Signature: sha256=<hex>." + _APPROVAL, {
        "url": {"type": "string", "description": "HTTPS receiver URL."},
        "events": {"type": "array", "items": {"type": "string", "enum": WEBHOOK_EVENTS}, "description": "Events to subscribe to."},
    }, ["url", "events"]),
    _schema("famulor_delete_webhook", "Delete a webhook subscription." + _APPROVAL,
            {"webhook_id": _id("Webhook ID.")}, ["webhook_id"]),
]

TOOLS: list[tuple[str, dict, Callable[..., str]]] = [
    (schema["name"], schema, _h(_HANDLERS[schema["name"]])) for schema in SCHEMAS
]

__all__ = ["REQUIRES_ENV", "SCHEMAS", "TOOLS", "available", "make_client"]
