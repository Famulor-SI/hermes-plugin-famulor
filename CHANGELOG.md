# Changelog

## Unreleased

- Enforce the configured API origin and refuse HTTP redirects.
- Read webhook signing secrets from the Hermes profile (`FAMULOR_WEBHOOK_SECRET`).
- Show submitted fields and campaign recipients in approval previews.

## 0.1.0 — 2026-12-23

- Initial release: 20 Famulor API v1 tools (14 read-only, 6 write/outbound).
- `pre_tool_call` hook escalates every write/outbound tool to Hermes human approval (fails closed when unattended).
- HTTPS-only `FAMULOR_BASE_URL` validation for white-label hosts.
- `famulor_connector.webhook.verify_signature` for `X-Famulor-Signature: sha256=<hex>`.
