import pytest
from fastapi.testclient import TestClient

from hivemind.config import Settings
from hivemind.server import create_app

EXPECTED_TOOLS = {
    "brain_read", "brain_search", "brain_add", "brain_update", "brain_remove", "brain_history", "brain_undo",
    "task_create", "task_list", "task_contribute", "task_resolve",
    "war_room_run", "war_room_list",
}


def make_settings(tmp_path, token=None):
    return Settings(data_dir=tmp_path / "brain", api_token=token, host="127.0.0.1", port=8765,
                    request_timeout=10, max_tokens=500)


@pytest.fixture
def client(tmp_path, monkeypatch):
    for var in ["OPENROUTER_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY"]:
        monkeypatch.delenv(var, raising=False)
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://localhost",
                    client=("127.0.0.1", 5000)) as c:
        yield c


def rpc(client, method, params=None, msg_id=1, headers=None, path="/mcp"):
    body = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post(path, json=body, headers=headers or {})


def call(client, name, arguments=None):
    res = rpc(client, "tools/call", {"name": name, "arguments": arguments or {}})
    assert res.status_code == 200, res.text
    return res.json()["result"]


def test_initialize_and_tools_list(client):
    res = rpc(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "0"}})
    assert res.status_code == 200
    data = res.json()
    assert data["jsonrpc"] == "2.0" and data["id"] == 1
    assert data["result"]["protocolVersion"] == "2025-03-26"
    assert "tools" in data["result"]["capabilities"]
    assert data["result"]["serverInfo"]["name"] == "hivemind-mcp"

    tools = rpc(client, "tools/list").json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert EXPECTED_TOOLS <= names
    for t in tools:
        assert t["inputSchema"]["type"] == "object"
        assert t["description"]


def test_notification_returns_202(client):
    res = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert res.status_code == 202


def test_brain_tools_roundtrip(client):
    added = call(client, "brain_add", {"text": "Likes concise answers", "source": "chatgpt", "category": "profile"})
    assert added["isError"] is False
    entry_id = added["structuredContent"]["entry"]["id"]

    found = call(client, "brain_search", {"query": "concise", "source": "chatgpt"})
    assert [r["id"] for r in found["structuredContent"]["results"]] == [entry_id]

    read = call(client, "brain_read", {"category": "profile"})
    assert read["structuredContent"]["count"] == 1

    history = call(client, "brain_history", {})
    assert history["structuredContent"]["history"][0]["source"] == "chatgpt"

    removed = call(client, "brain_remove", {"id": entry_id, "source": "gemini"})
    assert removed["isError"] is False
    undone = call(client, "brain_undo", {})
    assert undone["isError"] is False
    assert call(client, "brain_read", {})["structuredContent"]["count"] == 1

    missing = call(client, "brain_remove", {"id": "hm-00000000"})
    assert missing["isError"] is True
    bad_args = call(client, "brain_add", {})
    assert bad_args["isError"] is True


def test_task_tools(client):
    task = call(client, "task_create", {"title": "Name the app", "prompt": "Suggest a name", "created_by": "user"})
    task_id = task["structuredContent"]["task"]["id"]
    call(client, "task_contribute", {"task_id": task_id, "agent": "gemini", "response": "Hivemind"})
    listed = call(client, "task_list", {"status": "open"})["structuredContent"]["tasks"]
    assert listed[0]["contributions"][0]["agent"] == "gemini"
    resolved = call(client, "task_resolve", {"task_id": task_id, "verdict": "Call it Hivemind"})
    assert resolved["structuredContent"]["saved_to_brain"]["category"] == "decisions"


def test_war_room_tools_demo(client):
    session = call(client, "war_room_run", {"question": "Tabs or spaces?", "mode": "demo", "save_to_brain": True})
    data = session["structuredContent"]
    assert data["demo"] is True
    assert data["stage3_synthesis"]["saved_to_brain"]
    listed = call(client, "war_room_list", {})["structuredContent"]["sessions"]
    assert listed[0]["session_id"] == data["session_id"]
    one = call(client, "war_room_list", {"session_id": data["session_id"]})["structuredContent"]
    assert one["session_id"] == data["session_id"]


def test_unknown_method_and_tool(client):
    res = rpc(client, "does/not/exist").json()
    assert res["error"]["code"] == -32601
    res = rpc(client, "tools/call", {"name": "nope"}).json()
    assert res["error"]["code"] == -32602
    res = client.post("/mcp", content=b"{not json", headers={"content-type": "application/json"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == -32700


def test_batch(client):
    res = client.post("/mcp", json=[
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ])
    assert res.status_code == 200
    assert len(res.json()) == 1


def test_auth_enforced_when_token_set(tmp_path):
    token = "local-test-token-123"
    with TestClient(create_app(make_settings(tmp_path, token=token))) as c:
        assert rpc(c, "tools/list").status_code == 401
        assert rpc(c, "tools/list", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert rpc(c, "tools/list", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert rpc(c, "tools/list", headers={"X-API-Key": token}).status_code == 200
        assert rpc(c, "tools/list", path=f"/mcp/{token}").status_code == 200
        assert rpc(c, "tools/list", path="/mcp/wrong").status_code == 401
        assert c.get("/api/brain").status_code == 401
        assert c.get("/api/brain", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert c.get("/api/health").status_code == 200
        assert c.get("/").status_code == 200


def test_no_token_rejects_non_loopback_clients(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app, client=("203.0.113.9", 5000)) as c:
        assert rpc(c, "tools/list").status_code == 401
        assert c.get("/api/status").status_code == 401


def test_dashboard_and_rest_routes(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    for label in ("Shared Brain", "AI War Room", "Handoff Board", "Connect AIs"):
        assert label in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200

    assert client.get("/api/health").json()["ok"] is True
    status = client.get("/api/status").json()
    assert status["mcp_path"] == "/mcp"
    assert status["war_room"]["default_mode"] == "demo"

    added = client.post("/api/brain", json={"text": "Dashboard memory", "source": "user", "category": "notes"})
    assert added.status_code == 200
    entry_id = added.json()["entry"]["id"]
    assert client.get("/api/brain").json()["count"] == 1
    assert client.get("/api/brain/search", params={"q": "dashboard"}).json()["results"]
    assert client.get("/api/brain/history").json()["history"]
    assert client.delete(f"/api/brain/{entry_id}").status_code == 200
    assert client.post("/api/brain/undo", json={}).status_code == 200
    assert client.get("/api/brain").json()["count"] == 1
    assert client.post("/api/brain", json={"text": ""}).status_code == 400

    task = client.post("/api/tasks", json={"title": "T", "prompt": "P"}).json()["task"]
    assert client.post(f"/api/tasks/{task['id']}/contribute", json={"agent": "grok", "response": "R"}).status_code == 200
    assert client.post(f"/api/tasks/{task['id']}/resolve", json={"verdict": "V"}).status_code == 200
    assert len(client.get("/api/tasks", params={"status": "resolved"}).json()["tasks"]) == 1

    war = client.post("/api/war-room", json={"question": "Demo?", "mode": "demo"})
    assert war.status_code == 200 and war.json()["demo"] is True
    sid = war.json()["session_id"]
    assert client.get(f"/api/war-room/{sid}").status_code == 200
    assert client.get("/api/war-room").json()["sessions"]
    assert client.get("/api/war-room/wr-missing").status_code == 404


def test_transport_contract(client, monkeypatch):
    version = "2025-11-25"
    headers = {"MCP-Protocol-Version": version, "Accept": "application/json, text/event-stream"}
    assert rpc(client, "initialize", {"protocolVersion": "future"}).headers["MCP-Protocol-Version"] == version
    assert rpc(client, "ping", headers={"MCP-Protocol-Version": "invalid"}).status_code == 400
    assert client.get("/mcp", headers=headers).status_code == 405
    assert client.post("/mcp", headers=headers, json=[{}]).status_code == 400
    assert client.post("/mcp", content="{}").status_code == 415
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "result": {}}).status_code == 202
    assert rpc(client, "ping", headers={"Origin": "https://other.example"}).status_code == 403
    assert rpc(client, "ping", headers={"Host": "other.example"}).status_code == 401
    assert rpc(client, "ping", headers={"Origin": "http://localhost"}).status_code == 200
    tools = rpc(client, "tools/list", headers=headers).json()["result"]["tools"]
    for tool in tools:
        hints = tool["annotations"]
        assert hints["openWorldHint"] == (tool["name"] == "war_room_run")
        additive = tool["name"] in {"brain_add", "task_create", "task_contribute"}
        assert hints["destructiveHint"] == (not hints["readOnlyHint"] and not additive)
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "tools/call", "params": {
        "name": "brain_add", "arguments": {"text": "never written"}}}).status_code == 400
    assert call(client, "brain_read")["structuredContent"]["count"] == 0
    assert rpc(client, "tools/call", {"name": "brain_read", "arguments": []}).json()["result"]["isError"]
    assert rpc(client, "ping", []).json()["error"]["code"] == -32602
    for raw in (b"\xff", b'{"id":NaN}', br'{"method":"\ud800"}'):
        assert client.post("/mcp", content=raw, headers={"content-type": "application/json"}).status_code == 400

    def fail(*args):
        raise RuntimeError("private details")
    monkeypatch.setattr(client.app.state.services.brain, "read", fail)
    failure = rpc(client, "tools/call", {"name": "brain_read"})
    assert failure.json()["error"]["code"] == -32603 and "private" not in failure.text


def test_failed_session(tmp_path, monkeypatch):
    import httpx
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    seen = []

    def handler(request):
        import json
        seen.append((request.extensions["timeout"]["read"], json.loads(request.content)["max_tokens"]))
        return httpx.Response(429)
    with TestClient(create_app(make_settings(tmp_path), httpx.MockTransport(handler)),
                    base_url="http://localhost", client=("127.0.0.1", 5000)) as c:
        assert call(c, "war_room_run", {"question": "test", "models": ["test"]})["isError"]
        assert seen == [(10, 500)] * 3
        for bad in ({"models": [1]}, {"mode": 1}):
            assert c.post("/api/war-room", json={"question": "test", **bad}).status_code == 400
        (tmp_path / "brain" / "tasks.json").write_text("{")
        assert c.get("/api/status").status_code == 400


@pytest.mark.parametrize("public, forwarded", [
    ("https://brain.example", {"x-forwarded-proto": "https", "x-forwarded-host": "brain.example"}),
    ("https://node.example.ts.net", {"host": "node.example.ts.net", "x-forwarded-proto": "https"}),
], ids=["cloudflare-tunnel", "tailscale-funnel"])
def test_proxy_origin(tmp_path, monkeypatch, public, forwarded):
    from hivemind.config import load_settings
    monkeypatch.setenv("HIVEMIND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HIVEMIND_API_TOKEN", "local")
    monkeypatch.setenv("HIVEMIND_TRUSTED_PROXIES", "127.0.0.1/32, ::1")
    headers = {"Authorization": "Bearer local", "Origin": public, **forwarded}
    with TestClient(create_app(load_settings()), client=("127.0.0.1", 1)) as c:
        assert c.get("/api/status", headers=headers).status_code == 200
        assert rpc(c, "ping", headers=headers).status_code == 200
        assert rpc(c, "ping", headers={**headers, "Origin": "https://wrong.example"}).status_code == 403
        assert rpc(c, "ping", headers={**headers, "x-forwarded-proto": "https,http"}).status_code == 403
    with TestClient(create_app(load_settings()), client=("203.0.113.1", 1)) as c:
        assert rpc(c, "ping", headers=headers).status_code == 403
    monkeypatch.setenv("HIVEMIND_ALLOWED_ORIGINS", public + ", https://second.example")
    with TestClient(create_app(load_settings())) as c:
        assert rpc(c, "ping", headers={"Origin": public, "Authorization": "Bearer local"}).status_code == 200
        assert rpc(c, "ping", headers={**headers, "Origin": public + ".other"}).status_code == 403


def test_no_test_host_shortcut(tmp_path, client):
    with TestClient(create_app(make_settings(tmp_path))) as c:
        assert c.get("/api/status").status_code == 401
    assert "start of each conversation" in rpc(client, "initialize").json()["result"]["instructions"]


def test_replay_across_interfaces(client):
    args = {"question": "Demo?", "mode": "demo"}
    result = client.post("/api/war-room", json=args, headers={"Idempotency-Key": "sample"})
    replay = call(client, "war_room_run", {**args, "idempotency_key": "sample"})
    assert result.json()["session_id"] == replay["structuredContent"]["session_id"]
    assert len(client.get("/api/war-room").json()["sessions"]) == 1
