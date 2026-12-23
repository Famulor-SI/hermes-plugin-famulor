import hashlib
import hmac
import json
import re
from pathlib import Path

import pytest

import famulor_connector
from famulor_connector import client as client_mod
from famulor_connector import hooks, tools, webhook
from famulor_connector.client import (
    FamulorAPIError,
    FamulorClient,
    FamulorError,
    FamulorWriteUncertainError,
    normalize_base_url,
)

ROOT = Path(__file__).resolve().parents[1]
KEY = "fam_test_0123456789"


class FakeTransport:
    def __init__(self, status=200, payload=None, raw=None, exc=None):
        self.status, self.payload, self.raw, self.exc = status, payload, raw, exc
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers),
                           "body": json.loads(body) if body else None})
        if self.exc:
            raise self.exc
        if self.raw is not None:
            return self.status, self.raw
        return self.status, json.dumps(self.payload if self.payload is not None else {"data": {}}).encode()


@pytest.fixture
def fake(monkeypatch):
    transport = FakeTransport(payload={"data": [{"id": "x1"}], "meta": {"pagination": {}}})
    secrets = {"FAMULOR_API_KEY": KEY}
    monkeypatch.setattr(tools, "get_secret", lambda name, default="": secrets.get(name, default))
    monkeypatch.setattr(tools, "make_client",
                        lambda: FamulorClient(secrets["FAMULOR_API_KEY"], secrets.get("FAMULOR_BASE_URL"), transport=transport))
    transport.secrets = secrets
    return transport


def run(name, args=None):
    handler = {n: h for n, _, h in tools.TOOLS}[name]
    return json.loads(handler(args or {}))


# ---------------------------------------------------------------- read tools
READ_CASES = [
    ("famulor_get_account", {}, "GET", "/me", {}),
    ("famulor_get_balance", {}, "GET", "/balance", {}),
    ("famulor_list_assistants", {"limit": 5, "offset": 10}, "GET", "/assistants", {"limit": "5", "offset": "10"}),
    ("famulor_get_assistant", {"assistant_id": "a-1"}, "GET", "/assistants/a-1", {}),
    ("famulor_list_calls", {"assistant_id": "a1", "direction": "outbound", "success": True, "from": "2026-01-01", "limit": 3},
     "GET", "/calls", {"assistant_id": "a1", "direction": "outbound", "success": "true", "from": "2026-01-01", "limit": "3"}),
    ("famulor_get_call", {"call_id": "c1"}, "GET", "/calls/c1", {}),
    ("famulor_get_call_recording", {"call_id": "c1", "expires_in": 600}, "GET", "/calls/c1/recording", {"expires_in": "600"}),
    ("famulor_list_campaigns", {"status": "running"}, "GET", "/campaigns", {"status": "running"}),
    ("famulor_get_campaign", {"campaign_id": "k1"}, "GET", "/campaigns/k1", {}),
    ("famulor_list_campaign_leads", {"campaign_id": "k1", "limit": 2}, "GET", "/campaigns/k1/leads", {"limit": "2"}),
    ("famulor_list_phone_numbers", {"country": "DE"}, "GET", "/phone-numbers", {"country": "DE"}),
    ("famulor_list_knowledge_bases", {}, "GET", "/knowledge-bases", {}),
    ("famulor_get_knowledge_base", {"knowledge_base_id": "kb1"}, "GET", "/knowledge-bases/kb1", {}),
    ("famulor_list_webhooks", {}, "GET", "/webhooks", {}),
]


def _split(url):
    from urllib.parse import parse_qsl, urlsplit
    parts = urlsplit(url)
    return parts.path, dict(parse_qsl(parts.query))


@pytest.mark.parametrize("name,args,method,path,query", READ_CASES)
def test_read_tools(fake, name, args, method, path, query):
    out = run(name, args)
    assert out == {"success": True, "data": fake.payload}
    call = fake.calls[-1]
    got_path, got_query = _split(call["url"])
    assert call["method"] == method
    assert got_path == "/api/v1" + path
    assert got_query == query
    assert call["body"] is None
    assert call["url"].startswith("https://app.famulor.io/api/v1/")


# ---------------------------------------------------------------- write tools
WRITE_CASES = [
    ("famulor_create_assistant", {"fields": {"name": "Bot", "mode": "pipeline"}}, "POST", "/assistants", {"name": "Bot", "mode": "pipeline"}),
    ("famulor_update_assistant", {"assistant_id": "a1", "fields": {"name": "New"}}, "PATCH", "/assistants/a1", {"name": "New"}),
    ("famulor_start_call", {"assistant_id": "a1", "to_number": "+4915100000000", "variables": {"x": "1"}},
     "POST", "/calls", {"assistant_id": "a1", "to_number": "+4915100000000", "variables": {"x": "1"}}),
    ("famulor_add_campaign_lead", {"campaign_id": "k1", "phone": "+491510000", "name": "Max"},
     "POST", "/campaigns/k1/leads", {"phone": "+491510000", "name": "Max"}),
    ("famulor_create_webhook", {"url": "https://example.com/hook", "events": ["call.completed"], "secret": "s" * 20},
     "POST", "/webhooks", {"url": "https://example.com/hook", "events": ["call.completed"], "secret": "s" * 20}),
    ("famulor_delete_webhook", {"webhook_id": "w1"}, "DELETE", "/webhooks/w1", None),
]


@pytest.mark.parametrize("name,args,method,path,body", WRITE_CASES)
def test_write_tools(fake, name, args, method, path, body):
    fake.payload = {"data": {"id": "new"}}
    fake.status = 201
    out = run(name, args)
    assert out["success"] is True
    call = fake.calls[-1]
    assert call["method"] == method
    assert _split(call["url"])[0] == "/api/v1" + path
    assert call["body"] == body
    if body is not None:
        assert call["headers"]["Content-Type"] == "application/json"


@pytest.mark.parametrize("name,args", [
    ("famulor_start_call", {"assistant_id": "a1"}),
    ("famulor_add_campaign_lead", {"campaign_id": "k1"}),
    ("famulor_create_webhook", {"url": "http://insecure", "events": ["call.completed"], "secret": "s" * 20}),
    ("famulor_create_webhook", {"url": "https://ok", "events": ["nope"], "secret": "s" * 20}),
    ("famulor_create_webhook", {"url": "https://ok", "events": ["call.completed"], "secret": "short"}),
    ("famulor_update_assistant", {"assistant_id": "a1", "fields": {}}),
    ("famulor_get_assistant", {"assistant_id": "../balance"}),
    ("famulor_get_call", {"call_id": "a/b"}),
    ("famulor_list_assistants", {"limit": 0}),
    ("famulor_list_assistants", {"limit": True}),
])
def test_invalid_args_rejected_without_request(fake, name, args):
    out = run(name, args)
    assert out["success"] is False
    assert fake.calls == []


def test_write_uncertain_on_5xx(fake):
    fake.status, fake.payload = 503, {"message": "busy"}
    out = run("famulor_start_call", {"assistant_id": "a1", "to_number": "+49151"})
    assert out["state"] == "write_may_have_succeeded" and out["retry_safe"] is False


def test_write_uncertain_on_timeout(fake):
    fake.exc = TimeoutError()
    out = run("famulor_delete_webhook", {"webhook_id": "w1"})
    assert out["error_type"] == "FamulorWriteUncertainError"


def test_write_certain_failure_on_422(fake):
    fake.status, fake.payload = 422, {"message": "invalid number"}
    out = run("famulor_start_call", {"assistant_id": "a1", "to_number": "+49151"})
    assert out["error_type"] == "FamulorAPIError" and "invalid number" in out["error"]


def test_read_error_reports_status(fake):
    fake.status, fake.payload = 401, {"error": {"message": "Unauthenticated"}}
    out = run("famulor_list_assistants")
    assert out["success"] is False and "401" in out["error"] and KEY not in json.dumps(out)


def test_non_json_success_is_error(fake):
    fake.raw = b"<html>"
    assert run("famulor_get_balance")["error_type"] == "FamulorError"


def test_tool_without_secret_reports_error(monkeypatch):
    monkeypatch.setattr(tools, "get_secret", lambda name, default="": "")
    assert tools.available() is False
    out = json.loads({n: h for n, _, h in tools.TOOLS}["famulor_get_balance"]({}))
    assert out["success"] is False


def test_available_and_make_client(monkeypatch):
    monkeypatch.setattr(tools, "get_secret", lambda name, default="": {"FAMULOR_API_KEY": KEY, "FAMULOR_BASE_URL": "https://voice.example.com"}.get(name, default))
    assert tools.available() is True
    c = tools.make_client()
    assert c.base_url == "https://voice.example.com/api/v1"
    monkeypatch.setattr(tools, "get_secret", None)
    assert tools.available() is False
    with pytest.raises(RuntimeError):
        tools.make_client()


# ---------------------------------------------------------------- auth & base url
def test_auth_header_and_no_workspace_header():
    t = FakeTransport()
    FamulorClient(KEY, transport=t).get_balance()
    headers = t.calls[0]["headers"]
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Accept"] == "application/json"
    assert not any("workspace" in h.lower() for h in headers)


def test_repr_redacts_key():
    assert KEY not in repr(FamulorClient(KEY))


@pytest.mark.parametrize("key", ["", "   ", "fam_a b", "fam_\n1", None])
def test_bad_keys_rejected(key):
    with pytest.raises(ValueError):
        FamulorClient(key)


@pytest.mark.parametrize("value,expected", [
    (None, "https://app.famulor.io/api/v1"),
    ("", "https://app.famulor.io/api/v1"),
    ("https://app.famulor.io", "https://app.famulor.io/api/v1"),
    ("https://voice.example.com/", "https://voice.example.com/api/v1"),
    ("https://Voice.Example.com/api/v1/", "https://voice.example.com/api/v1"),
])
def test_base_url_accepted(value, expected):
    assert normalize_base_url(value) == expected


@pytest.mark.parametrize("value", [
    "http://app.famulor.io/api/v1",
    "ftp://app.famulor.io",
    "https://app.famulor.de/api/v1",
    "https://APP.FAMULOR.DE",
    "https://app.famulor.io/api/user/assistants",
    "https://voice.example.com/api/user",
    "https://voice.example.com/other",
    "https://user:pw@voice.example.com",
    "https://voice.example.com:8443",
    "https://127.0.0.1/api/v1",
    "https://voice.example.com/api/v1?x=1",
    "app.famulor.io",
])
def test_base_url_rejected(value):
    with pytest.raises(ValueError):
        normalize_base_url(value)


def test_requests_use_custom_base():
    t = FakeTransport()
    FamulorClient(KEY, "https://voice.example.com", transport=t).list_assistants(limit=1)
    assert t.calls[0]["url"] == "https://voice.example.com/api/v1/assistants?limit=1"


def test_read_transport_error_is_generic_and_keyless():
    t = FakeTransport(exc=OSError("boom " + KEY))
    with pytest.raises(FamulorError) as info:
        FamulorClient(KEY, transport=t).get_balance()
    assert KEY not in str(info.value)
    assert not isinstance(info.value, FamulorWriteUncertainError)


def test_api_error_class():
    t = FakeTransport(status=404, payload={"message": "not found"})
    with pytest.raises(FamulorAPIError) as info:
        FamulorClient(KEY, transport=t).get_call("c1")
    assert info.value.status == 404


# ---------------------------------------------------------------- webhook HMAC
SECRET = "whsec_0123456789abcdef"
BODY = b'{"event":"call.completed","data":{"id":"c1"}}'


def _sig(body=BODY, secret=SECRET):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_webhook_valid():
    assert webhook.verify_signature(SECRET, BODY, _sig())
    assert webhook.verify_signature(SECRET, BODY, _sig().upper().replace("SHA256=", "sha256="))
    assert webhook.compute_signature(SECRET, BODY) == _sig()


@pytest.mark.parametrize("header", [
    None, "", "sha256=", "sha256=" + "0" * 64, _sig()[7:], "sha1=" + _sig()[7:],
    "SHA256=" + _sig()[7:], _sig() + "00", _sig()[:-2], "sha256=" + "z" * 64,
])
def test_webhook_invalid(header):
    assert webhook.verify_signature(SECRET, BODY, header) is False


def test_webhook_tampered_body_and_wrong_secret():
    assert webhook.verify_signature(SECRET, BODY + b" ", _sig()) is False
    assert webhook.verify_signature("other-secret-123456", BODY, _sig()) is False
    assert webhook.verify_signature("", BODY, _sig()) is False
    assert webhook.verify_signature(SECRET, BODY.decode(), _sig()) is False


def test_webhook_uses_constant_time_compare(monkeypatch):
    seen = []
    real = hmac.compare_digest

    def spy(a, b):
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(webhook.hmac, "compare_digest", spy)
    assert webhook.verify_signature(SECRET, BODY, _sig())
    assert len(seen) == 1
    src = (ROOT / "famulor_connector" / "webhook.py").read_text()
    assert "compare_digest" in src and "==" not in src.split("def verify_signature")[1]


# ---------------------------------------------------------------- pre_tool_call hook
@pytest.mark.parametrize("name", sorted(hooks.READ_TOOLS))
def test_hook_allows_reads(name):
    assert hooks.pre_tool_call(name, {}) is None


@pytest.mark.parametrize("name,args", [(c[0], c[1]) for c in WRITE_CASES])
def test_hook_escalates_writes(name, args):
    decision = hooks.pre_tool_call(name, args)
    assert decision["action"] == "approve"
    assert decision["message"] and len(decision["message"]) <= 400
    assert re.fullmatch(name + r":[0-9a-f]{16}", decision["rule_key"])


def test_hook_rule_key_changes_with_args():
    a = hooks.pre_tool_call("famulor_start_call", {"assistant_id": "a1", "to_number": "+491"})
    b = hooks.pre_tool_call("famulor_start_call", {"assistant_id": "a1", "to_number": "+492"})
    assert a["rule_key"] != b["rule_key"]


def test_hook_masks_phone_and_mentions_real_call():
    d = hooks.pre_tool_call("famulor_start_call", {"assistant_id": "a1", "to_number": "+4915112345678"})
    assert "REAL outbound phone call" in d["message"]
    assert "+4915112345678" not in d["message"] and d["message"].endswith(")") and "5678" in d["message"]


def test_hook_fails_closed_for_unknown_famulor_tool_and_bad_args():
    assert hooks.pre_tool_call("famulor_future_delete_everything", {})["action"] == "approve"
    assert hooks.pre_tool_call("famulor_update_assistant", None)["action"] == "approve"
    assert hooks.pre_tool_call("famulor_update_assistant", {"fields": "bad"})["action"] == "approve"


def test_hook_ignores_foreign_tools():
    assert hooks.pre_tool_call("terminal", {"command": "ls"}) is None
    assert hooks.pre_tool_call(None) is None


def test_every_tool_classified():
    names = {n for n, _, _ in tools.TOOLS}
    assert names == hooks.READ_TOOLS | hooks.WRITE_TOOLS
    assert not hooks.READ_TOOLS & hooks.WRITE_TOOLS
    for n in hooks.WRITE_TOOLS:
        schema = {s["name"]: s for s in tools.SCHEMAS}[n]
        assert "human approval" in schema["description"]


# ---------------------------------------------------------------- register / plugin.yaml parity
class Ctx:
    def __init__(self):
        self.tools, self.hooks = [], []

    def register_tool(self, **kw):
        self.tools.append(kw)

    def register_hook(self, name, fn):
        self.hooks.append((name, fn))


def _yaml_list(text, key):
    m = re.search(rf"^{key}:\n((?:  - .+\n)+)", text, re.MULTILINE)
    return [line.strip()[2:] for line in m.group(1).splitlines()] if m else []


def test_register_and_manifest_parity():
    ctx = Ctx()
    famulor_connector.register(ctx)
    manifest = (ROOT / "plugin.yaml").read_text()
    assert _yaml_list(manifest, "provides_tools") == [t["name"] for t in ctx.tools]
    assert _yaml_list(manifest, "provides_hooks") == [h[0] for h in ctx.hooks]
    assert _yaml_list(manifest, "requires_env") == ["FAMULOR_API_KEY"]
    assert re.search(r"^name: famulor$", manifest, re.MULTILINE)
    assert re.search(r"^version: 0\.1\.0$", manifest, re.MULTILINE)
    assert re.search(r"^kind: tools$", manifest, re.MULTILINE)
    assert re.search(r'^requires_hermes: ">=0\.21\.4"$', manifest, re.MULTILINE)
    assert ctx.hooks[0][1] is hooks.pre_tool_call
    assert len(ctx.tools) == 20


def test_register_tool_kwargs():
    ctx = Ctx()
    famulor_connector.register(ctx)
    for t in ctx.tools:
        assert t["toolset"] == "famulor"
        assert t["schema"]["name"] == t["name"]
        assert t["schema"]["parameters"]["additionalProperties"] is False
        assert set(t["schema"]["parameters"]["required"]) <= set(t["schema"]["parameters"]["properties"])
        assert t["check_fn"] is tools.available
        assert t["requires_env"] == ["FAMULOR_API_KEY"]
        assert callable(t["handler"])


def test_root_entry_point_exports_register():
    src = (ROOT / "__init__.py").read_text()
    assert "from .famulor_connector import register" in src and "__all__ = [\"register\"]" in src


def test_readme_documents_every_tool_and_links():
    readme = (ROOT / "README.md").read_text()
    for name, _, _ in tools.TOOLS:
        assert f"`{name}`" in readme
    assert "https://github.com/Famulor-SI/hermes-plugin-famulor" in readme
    assert "https://app.famulor.io/mcp" in readme
    links = re.findall(r"https://github\.com/[^\s)\"']+", "".join(p.read_text() for p in ROOT.rglob("*") if p.suffix in {".md", ".py", ".yaml"}))
    assert links and all(link.startswith("https://github.com/Famulor-SI/") for link in links)


def test_no_dangerous_constructs():
    banned = re.compile(r"\b(subprocess|os\.system|os\.popen|eval\(|exec\(|__import__|pickle|marshal)")
    for path in (ROOT / "famulor_connector").glob("*.py"):
        assert not banned.search(path.read_text()), path
    assert client_mod.DEFAULT_BASE_URL == "https://app.famulor.io/api/v1"
