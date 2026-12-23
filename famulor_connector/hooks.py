"""pre_tool_call hook: every write or outbound tool needs human approval."""

from __future__ import annotations

import hashlib
import json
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

_MAX_MESSAGE = 400


def _s(value: object, limit: int = 80) -> str:
    text = " ".join(str(value).split()) if value is not None else "?"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _mask_phone(value: object) -> str:
    text = str(value or "")
    return text if len(text) <= 4 else "*" * (len(text) - 4) + text[-4:]


def _message(tool: str, args: dict) -> str:
    if tool == "famulor_start_call":
        return (
            f"Place a REAL outbound phone call with assistant {_s(args.get('assistant_id'))} "
            f"to {_mask_phone(args.get('to_number'))} (billed to the Famulor account)"
        )
    if tool == "famulor_add_campaign_lead":
        return f"Add a lead to campaign {_s(args.get('campaign_id'))}; a running campaign may call or message it"
    if tool == "famulor_create_assistant":
        return f"Create Famulor assistant {_s(args.get('name') or (args.get('fields') or {}).get('name'))}"
    if tool == "famulor_update_assistant":
        keys = sorted((args.get("fields") or {}).keys()) if isinstance(args.get("fields"), dict) else []
        return f"Update Famulor assistant {_s(args.get('assistant_id'))} fields: {_s(', '.join(keys) or 'none')}"
    if tool == "famulor_create_webhook":
        return f"Create a Famulor webhook to {_s(args.get('url'), 120)} for events {_s(args.get('events'))}"
    if tool == "famulor_delete_webhook":
        return f"Delete Famulor webhook {_s(args.get('webhook_id'))}"
    return f"Approve {tool}"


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
        message = message[: _MAX_MESSAGE - 3] + "..."
    return {"action": "approve", "message": message, "rule_key": _rule_key(tool_name, args)}
