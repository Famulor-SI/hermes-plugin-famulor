"""pre_tool_call hook: every write or outbound tool needs human approval."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

READ_TOOLS = frozenset({
    "famulor_get_account",
    "famulor_get_balance",
    "famulor_list_assistants",
    "famulor_get_assistant",
    "famulor_list_calls",
    "famulor_get_call",
    "famulor_get_call_recording",
    "famulor_list_campaigns",
    "famulor_get_campaign",
    "famulor_list_campaign_leads",
    "famulor_list_phone_numbers",
    "famulor_list_knowledge_bases",
    "famulor_get_knowledge_base",
    "famulor_list_webhooks",
})

WRITE_TOOLS = frozenset({
    "famulor_create_assistant",
    "famulor_update_assistant",
    "famulor_start_call",
    "famulor_add_campaign_lead",
    "famulor_create_webhook",
    "famulor_delete_webhook",
})

_MAX_MESSAGE = 4000
_SENSITIVE = re.compile(r"secret|password|passwd|token|api[_-]?key|authorization|credential", re.IGNORECASE)


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): "[redacted]" if _SENSITIVE.search(str(k)) else _safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_safe(v) for v in value]
    return value


def _s(value: object, limit: int = 200) -> str:
    text = " ".join(str(value).split()) if value is not None else "?"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _mask_phone(value: object) -> str:
    text = str(value or "")
    return text if len(text) <= 4 else "*" * (len(text) - 4) + text[-4:]


def _details(args: dict, exclude: tuple[str, ...] = ()) -> str:
    shown = {k: v for k, v in args.items() if k not in exclude}
    if not shown:
        return ""
    return " Submitted: " + json.dumps(_safe(shown), ensure_ascii=True, sort_keys=True, default=str)


def _message(tool: str, args: dict) -> str:
    if tool == "famulor_start_call":
        return (
            f"Place a REAL outbound phone call with assistant {_s(args.get('assistant_id'))} "
            f"to {_mask_phone(args.get('to_number'))} (billed to the Famulor account)"
            + _details(args, ("assistant_id", "to_number"))
        )
    if tool == "famulor_add_campaign_lead":
        recipient = []
        for key in ("name", "phone", "email"):
            if args.get(key):
                recipient.append(f"{key}={json.dumps(args[key], ensure_ascii=True, default=str)}")
        who = ", ".join(recipient) or "unspecified recipient"
        return (
            f"Add a lead to campaign {_s(args.get('campaign_id'))}; recipient: {who}; "
            "a running campaign may call or message it."
            + _details(args, ("campaign_id", "name", "phone", "email"))
        )
    if tool == "famulor_create_assistant":
        return "Create Famulor assistant." + _details(args)
    if tool == "famulor_update_assistant":
        return f"Update Famulor assistant {_s(args.get('assistant_id'))}." + _details(args, ("assistant_id",))
    if tool == "famulor_create_webhook":
        return "Create a Famulor webhook." + _details(args)
    if tool == "famulor_delete_webhook":
        return f"Delete Famulor webhook {_s(args.get('webhook_id'))}" + _details(args, ("webhook_id",))
    return f"Approve {tool}" + _details(args)


def _rule_key(tool: str, args: dict) -> str:
    digest = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return f"{tool}:{digest[:16]}"


def pre_tool_call(tool_name: str, args: dict | None = None, **_: Any):
    """Return None for read-only tools; an approval request for anything else.

    Unknown `famulor_*` tools are treated as writes (fail closed). Hermes shows
    the approval prompt to a person and denies the call when nobody is present.
    """
    if not isinstance(tool_name, str) or not tool_name.startswith("famulor_"):
        return None
    if tool_name in READ_TOOLS:
        return None
    args = args if isinstance(args, dict) else {}
    try:
        message = _message(tool_name, args)
    except Exception:  # noqa: BLE001 - a bad preview must never skip approval
        message = f"Approve {tool_name}"
    if len(message) > _MAX_MESSAGE:
        suffix = " ... [preview truncated; additional submitted content is not shown]"
        message = message[: _MAX_MESSAGE - len(suffix)] + suffix
    return {"action": "approve", "message": message, "rule_key": _rule_key(tool_name, args)}
