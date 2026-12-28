
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from famulor_connector import client as client_mod
from famulor_connector import hooks, tools
from famulor_connector.client import FamulorAPIError, FamulorClient, FamulorWriteUncertainError

KEY = "fam_test_0123456789"
SECRET = "profile-webhook-secret-123"


@pytest.fixture
def servers(monkeypatch):
    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    state = {"code": 302, "same": False, "first": [], "second": []}

    class Second(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            state["second"].append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"data": "followed"}')

        do_POST = do_GET

    second = ThreadingHTTPServer(("127.0.0.1", 0), Second)

    class First(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_any(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            state["first"].append((self.command, self.path, self.headers.get("Authorization")))
            if self.path == "/api/v1/me":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"data": "ok"}')
                return
            self.send_response(state["code"])
            if state["same"]:
                location = "/api/v1/me"
            else:
                location = f"http://127.0.0.1:{second.server_port}/stolen"
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST = do_PATCH = do_DELETE = handle_any

    first = ThreadingHTTPServer(("127.0.0.1", 0), First)
    for srv in (first, second):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{first.server_port}/api/v1"
    try:
        yield state
    finally:
        for srv in (first, second):
            srv.shutdown()
            srv.server_close()


def local_client(servers):
    c = FamulorClient(KEY, timeout=5)
    # Local HTTP servers exercise the real default transport without TLS setup.
    c.base_url = servers["url"]
    return c


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("same", [False, True])
def test_default_transport_refuses_redirects(servers, code, same):
    servers["code"] = code
    servers["same"] = same
    c = local_client(servers)
    with pytest.raises(FamulorAPIError) as info:
        c.get_balance()
    assert info.value.status == code
    assert servers["second"] == []
    assert servers["first"] == [("GET", "/api/v1/balance", f"Bearer {KEY}")]


def test_default_transport_refuses_write_redirect(servers):
    servers["code"] = 307
    c = local_client(servers)
    with pytest.raises(FamulorWriteUncertainError):
        c.create_webhook("https://example.com/hook", ["call.completed"], SECRET)
    assert servers["second"] == []
    assert len(servers["first"]) == 1


def test_default_transport_reads_configured_origin(servers):
    assert local_client(servers).get_account() == {"data": "ok"}


@pytest.mark.parametrize("path", ["https://evil.example.com/x", "//evil.example.com/x", "@evil.example.com/x", ""])
def test_client_rejects_paths_outside_api(path):
    calls = []

    def transport(*args):
        calls.append(args)
        return 200, b"{}"

    with pytest.raises(ValueError):
        FamulorClient(KEY, transport=transport).request("GET", path)
    assert calls == []


def test_default_client_uses_default_transport():
    assert FamulorClient(KEY)._transport is client_mod._default_transport


@pytest.fixture
def profile(monkeypatch):
    secrets = {"FAMULOR_API_KEY": KEY, "FAMULOR_WEBHOOK_SECRET": SECRET}
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "body": json.loads(body) if body else None})
        return 201, json.dumps({"data": {"id": "w1", "secret": SECRET}}).encode()

    monkeypatch.setattr(tools, "get_secret", lambda name, default="": secrets.get(name, default))
    monkeypatch.setattr(tools, "make_client", lambda: FamulorClient(KEY, transport=transport))
    return secrets, calls


def webhook(args):
    handler = {n: h for n, _, h in tools.TOOLS}["famulor_create_webhook"]
    return json.loads(handler(args))


ARGS = {"url": "https://example.com/hook", "events": ["call.completed"]}


def test_webhook_uses_profile_secret_and_redacts_response(profile):
    secrets, calls = profile
    schema = {s["name"]: s for s in tools.SCHEMAS}["famulor_create_webhook"]["parameters"]
    assert "secret" not in schema["properties"]
    assert schema["required"] == ["url", "events"]
    out = webhook(dict(ARGS))
    assert out["success"] is True
    assert calls[0]["body"]["secret"] == SECRET
    assert SECRET not in json.dumps(out)
    secrets["FAMULOR_WEBHOOK_SECRET"] = "another-profile-secret-456"
    webhook(dict(ARGS))
    assert calls[1]["body"]["secret"] == "another-profile-secret-456"


def test_webhook_rejects_model_supplied_secret(profile):
    _, calls = profile
    out = webhook({**ARGS, "secret": "model-supplied-secret-123"})
    assert out["success"] is False
    assert "FAMULOR_WEBHOOK_SECRET" in out["error"]
    assert "model-supplied-secret-123" not in json.dumps(out)
    assert calls == []


@pytest.mark.parametrize("value", [None, "", "short", "x" * 257])
def test_webhook_requires_valid_profile_secret(profile, monkeypatch, value):
    secrets, calls = profile
    monkeypatch.setenv("FAMULOR_WEBHOOK_SECRET", "environment-secret-must-not-be-used")
    if value is None:
        secrets.pop("FAMULOR_WEBHOOK_SECRET")
    else:
        secrets["FAMULOR_WEBHOOK_SECRET"] = value
    out = webhook(dict(ARGS))
    assert out["success"] is False
    assert calls == []


@pytest.mark.parametrize("tool,args,expected", [
    ("famulor_create_assistant", {"fields": {"name": "Reception", "system_prompt": "Greet callers", "mode": "pipeline"}},
     ["Reception", "Greet callers", "pipeline"]),
    ("famulor_update_assistant", {"assistant_id": "a1", "fields": {"name": "New name", "system_prompt": "New prompt"}},
     ["a1", "New name", "New prompt"]),
    ("famulor_add_campaign_lead", {"campaign_id": "k1", "name": "Max Muster", "phone": "+4915112345678",
                                   "email": "max@example.com", "custom_fields": {"city": "Kempten"}},
     ["k1", "Max Muster", "+4915112345678", "max@example.com", "Kempten"]),
    ("famulor_add_campaign_lead", {"campaign_id": "k1", "email": "only@example.com"}, ["only@example.com"]),
    ("famulor_start_call", {"assistant_id": "a1", "to_number": "+4915112345678", "phone_number_id": "p1",
                            "variables": {"topic": "booking"}}, ["a1", "5678", "p1", "booking"]),
    ("famulor_create_webhook", {"url": "https://example.com/hook", "events": ["call.completed", "booking.created"]},
     ["https://example.com/hook", "call.completed", "booking.created"]),
    ("famulor_delete_webhook", {"webhook_id": "w1"}, ["w1"]),
])
def test_previews_show_submitted_fields(tool, args, expected):
    decision = hooks.pre_tool_call(tool, args)
    assert decision["action"] == "approve"
    for text in expected:
        assert text in decision["message"]


def test_previews_redact_secrets_and_mark_truncation():
    d = hooks.pre_tool_call("famulor_update_assistant", {"assistant_id": "a1", "fields": {"webhook_secret": SECRET}})
    assert SECRET not in d["message"] and "[redacted]" in d["message"]
    d = hooks.pre_tool_call("famulor_create_webhook", {**ARGS, "secret": SECRET})
    assert SECRET not in d["message"]
    d = hooks.pre_tool_call("famulor_create_assistant", {"fields": {"system_prompt": "x" * 10000}})
    assert len(d["message"]) <= hooks._MAX_MESSAGE
    assert "preview truncated" in d["message"]
