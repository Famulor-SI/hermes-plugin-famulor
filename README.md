<p align="center"><img src="assets/famulor-logo.svg" alt="Famulor" height="56"></p>

# Famulor plugin for Hermes Agent

Hermes Agent tools for the [Famulor](https://famulor.io) AI voice agent platform (API v1):
assistants, call history, outbound calls, campaigns and leads, phone numbers, knowledge bases and signed webhooks.

Repository: https://github.com/Famulor-SI/hermes-plugin-famulor

## Disclosure

- Official plugin, published by Famulor (BEK Service GmbH), the maker of Famulor.
- Calls only the Famulor API v1 at `https://app.famulor.io/api/v1` (or your HTTPS white-label host set in `FAMULOR_BASE_URL`) with the profile-scoped secret `FAMULOR_API_KEY` sent as `Authorization: Bearer fam_...`.
- 14 tools are read-only. The 6 write/outbound tools (create assistant, update assistant, **start a real outbound phone call**, add a campaign lead, create webhook, delete webhook) escalate to Hermes human approval via a `pre_tool_call` hook and fail closed when no person is present.
- `famulor_start_call` places a real phone call and consumes Famulor credits; `famulor_add_campaign_lead` can cause a running campaign to call or message that lead.
- Pure Python standard library: no third-party dependencies, no shell commands, no `eval`/`exec`, no telemetry, no self-updater. Responses are returned to the agent as-is and may contain personal data (phone numbers, transcripts).

## Install

```bash
hermes plugins install famulor            # from the Hermes plugin catalog (once listed)
# or directly from GitHub
hermes plugins install https://github.com/Famulor-SI/hermes-plugin-famulor
```

The install prompt asks whether to enable the plugin now; otherwise run `hermes plugins enable famulor`.
Updates arrive only through a new catalog pin: `hermes plugins check-updates` then `hermes plugins update famulor`.

## Configuration

Provide the API key (Famulor → Settings → API keys) as a Hermes profile secret named exactly:

```
FAMULOR_API_KEY=fam_xxx
# optional, HTTPS white-label host only:
FAMULOR_BASE_URL=https://voice.example.com
# only needed to create webhooks (16-256 characters):
FAMULOR_WEBHOOK_SECRET=replace-with-your-signing-secret
```

The plugin reads these through Hermes' profile secret scope, never directly from the process environment.
Set `FAMULOR_WEBHOOK_SECRET` in your Hermes profile outside the chat. `famulor_create_webhook` does not accept a signing secret as a tool argument.
The HTTP client refuses all redirects and only sends requests to the configured API origin.
`FAMULOR_BASE_URL` must be `https://`; plain HTTP, `app.famulor.de` and `/api/user/*` routes are rejected.

## Tools

| Tool | Kind | Famulor API v1 |
|---|---|---|
| `famulor_get_account` | read | `GET /me` |
| `famulor_get_balance` | read | `GET /balance` |
| `famulor_list_assistants` | read | `GET /assistants` |
| `famulor_get_assistant` | read | `GET /assistants/{id}` |
| `famulor_list_calls` | read | `GET /calls` |
| `famulor_get_call` | read | `GET /calls/{id}` (transcript, summary, analysis) |
| `famulor_get_call_recording` | read | `GET /calls/{id}/recording` |
| `famulor_list_campaigns` | read | `GET /campaigns` |
| `famulor_get_campaign` | read | `GET /campaigns/{id}` |
| `famulor_list_campaign_leads` | read | `GET /campaigns/{id}/leads` |
| `famulor_list_phone_numbers` | read | `GET /phone-numbers` |
| `famulor_list_knowledge_bases` | read | `GET /knowledge-bases` |
| `famulor_get_knowledge_base` | read | `GET /knowledge-bases/{id}` |
| `famulor_list_webhooks` | read | `GET /webhooks` |
| `famulor_create_assistant` | **write – approval** | `POST /assistants` |
| `famulor_update_assistant` | **write – approval** | `PATCH /assistants/{id}` |
| `famulor_start_call` | **outbound call – approval** | `POST /calls` |
| `famulor_add_campaign_lead` | **write – approval** | `POST /campaigns/{id}/leads` |
| `famulor_create_webhook` | **write – approval** | `POST /webhooks` |
| `famulor_delete_webhook` | **write – approval** | `DELETE /webhooks/{id}` |

All tools return JSON: `{"success": true, "data": ...}` or `{"success": false, "error": ..., "error_type": ...}`.
If a write's outcome is unknown (timeout, 5xx) the result has `"state": "write_may_have_succeeded", "retry_safe": false` — check before retrying.

## Webhook signature verification

Famulor signs each webhook delivery with HMAC-SHA256 over the exact raw request body and sends `X-Famulor-Signature: sha256=<hex>`.

```python
from famulor_connector.webhook import verify_signature

ok = verify_signature(secret, raw_body_bytes, request.headers.get("X-Famulor-Signature"))
```

Verify the raw bytes before parsing JSON; the comparison is constant-time.

## Famulor MCP

Famulor also exposes a hosted MCP server at `https://app.famulor.io/mcp` for MCP-capable clients. This plugin uses the REST API v1 directly so it works without an MCP bridge.

## Development

```bash
python -m pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
