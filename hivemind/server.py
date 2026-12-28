"""HTTP server: Streamable HTTP MCP endpoint, REST API, and web dashboard."""

from __future__ import annotations

import hmac
import ipaddress
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .brain import Brain, BrainError
from .config import Settings, load_settings
from .mcp_tools import TOOLS, TOOL_NAMES, Services, call_tool, to_mcp_result
from .tasks import TaskBoard, TaskError
from .war_room import WarRoom, WarRoomError, availability

STATIC_DIR = Path(__file__).resolve().parent / "static"
SUPPORTED_PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]
LATEST_PROTOCOL = SUPPORTED_PROTOCOLS[0]

SERVER_INSTRUCTIONS = (
    "This is a shared brain for several AI assistants. At the start of a conversation, call brain_search "
    "or brain_read to learn what the other AIs already know. When the user shares a lasting fact, "
    "preference, or decision, save it with brain_add and set source to your own name. Keep memories short. "
    "Use the task tools to hand work to other AIs, and war_room_run to get a multi-model verdict."
)


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host in {"localhost", "testclient"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class MCPError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def create_app(settings: Settings | None = None, war_transport: Any = None) -> FastAPI:
    settings = settings or load_settings()
    brain = Brain(settings.data_dir)
    services = Services(brain=brain, tasks=TaskBoard(brain), war_room=WarRoom(brain, transport=war_transport))

    app = FastAPI(title="hivemind-mcp", version=__version__, docs_url=None, redoc_url=None)
    app.state.services = services
    app.state.settings = settings

    # ------------------------------------------------------------ auth
    def authorized(request: Request) -> bool:
        token = settings.api_token
        if not token:
            # No token configured: only allow loopback clients (localhost dev mode).
            client = request.client.host if request.client else None
            return _is_loopback(client)
        candidates = []
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            candidates.append(auth[7:].strip())
        if request.headers.get("x-api-key"):
            candidates.append(request.headers["x-api-key"].strip())
        # Middleware runs before routing, so read a /mcp/<token> path directly.
        if request.url.path.startswith("/mcp/"):
            candidates.append(request.url.path[len("/mcp/"):].strip("/"))
        return any(hmac.compare_digest(c.encode(), token.encode()) for c in candidates)

    def deny() -> JSONResponse:
        return JSONResponse(
            {"error": "Unauthorized. Send Authorization: Bearer <HIVEMIND_API_TOKEN>."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        protected = path == "/mcp" or path.startswith("/mcp/") or path.startswith("/api/")
        # /api/health stays public so tunnels and uptime checks can probe it.
        if protected and path != "/api/health" and not authorized(request):
            return deny()
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response

    # ------------------------------------------------------------ dashboard
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    # ------------------------------------------------------------ MCP
    async def handle_rpc(msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                    "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}
        method = msg["method"]
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        is_notification = "id" not in msg
        try:
            if method == "initialize":
                requested = params.get("protocolVersion") if isinstance(params, dict) else None
                version = requested if requested in SUPPORTED_PROTOCOLS else LATEST_PROTOCOL
                result = {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "hivemind-mcp", "title": "Hivemind Shared Brain", "version": __version__},
                    "instructions": SERVER_INSTRUCTIONS,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                    raise MCPError(-32602, "tools/call requires a tool name")
                name = params["name"]
                if name not in TOOL_NAMES:
                    raise MCPError(-32602, f"Unknown tool: {name}")
                payload, is_error = await call_tool(services, name, params.get("arguments"))
                result = to_mcp_result(payload, is_error)
            elif method in {"resources/list", "prompts/list"}:
                result = {"resources": []} if method == "resources/list" else {"prompts": []}
            elif method.startswith("notifications/"):
                return None
            else:
                raise MCPError(-32601, f"Method not found: {method}")
        except MCPError as exc:
            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": exc.code, "message": exc.message}}
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    async def mcp_post(request: Request) -> Response:
        try:
            body = json.loads(await request.body() or b"null")
        except json.JSONDecodeError:
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )
        if isinstance(body, list):
            if not body:
                return JSONResponse(
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch"}},
                    status_code=400,
                )
            replies = [r for r in [await handle_rpc(m) for m in body] if r is not None]
            if not replies:
                return Response(status_code=202)
            return JSONResponse(replies)
        reply = await handle_rpc(body)
        if reply is None:
            return Response(status_code=202)
        headers = {}
        if isinstance(body, dict) and body.get("method") == "initialize":
            headers["MCP-Protocol-Version"] = reply.get("result", {}).get("protocolVersion", LATEST_PROTOCOL)
        return JSONResponse(reply, headers=headers)

    async def mcp_get() -> Response:
        # This server does not open server-initiated SSE streams.
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Use POST for JSON-RPC messages."}},
            status_code=405,
            headers={"Allow": "POST"},
        )

    app.add_api_route("/mcp", mcp_post, methods=["POST"])
    app.add_api_route("/mcp/{token}", mcp_post, methods=["POST"])
    app.add_api_route("/mcp", mcp_get, methods=["GET"])
    app.add_api_route("/mcp/{token}", mcp_get, methods=["GET"])

    # ------------------------------------------------------------ REST API
    def error_response(exc: Exception, status: int = 400) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=status)

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "name": "hivemind-mcp", "version": __version__}

    @app.get("/api/status")
    async def status(request: Request) -> dict:
        base = str(request.base_url).rstrip("/")
        return {
            "version": __version__,
            "mcp_path": "/mcp",
            "mcp_url": base + "/mcp",
            "auth_required": bool(settings.api_token),
            "token_in_url_supported": bool(settings.api_token),
            "brain": brain.stats(),
            "war_room": availability().to_dict(),
            "tasks": {
                "open": len(services.tasks.list_tasks("open")),
                "resolved": len(services.tasks.list_tasks("resolved")),
            },
        }

    @app.get("/api/brain")
    async def api_brain(category: str | None = None, source: str | None = None):
        entries = brain.list_entries()
        if category:
            from .brain import normalize_category
            want = normalize_category(category)
            entries = [e for e in entries if e.category == want]
        if source:
            from .brain import normalize_source
            want_src = normalize_source(source)
            entries = [e for e in entries if e.source == want_src]
        return {"entries": [e.to_dict() for e in entries], "count": len(entries)}

    @app.get("/api/brain/search")
    async def api_search(q: str = "", source: str | None = None, category: str | None = None, limit: int = 50):
        return {"results": brain.search(q, source=source or None, category=category or None, limit=limit)}

    @app.post("/api/brain")
    async def api_add(request: Request):
        body = await _json_body(request)
        try:
            return brain.add(body.get("text", ""), source=body.get("source") or "user", category=body.get("category") or "notes")
        except BrainError as exc:
            return error_response(exc)

    @app.delete("/api/brain/{entry_id}")
    async def api_remove(entry_id: str):
        try:
            return brain.remove(entry_id, source="user")
        except BrainError as exc:
            return error_response(exc, 404)

    @app.get("/api/brain/history")
    async def api_history(limit: int = 50):
        return {"history": brain.history(limit)}

    @app.post("/api/brain/undo")
    async def api_undo(request: Request):
        body = await _json_body(request)
        try:
            return brain.undo(body.get("commit") or None, source="user")
        except BrainError as exc:
            return error_response(exc)

    @app.get("/api/tasks")
    async def api_tasks(status: str | None = None):
        try:
            return {"tasks": services.tasks.list_tasks(status)}
        except TaskError as exc:
            return error_response(exc)

    @app.post("/api/tasks")
    async def api_task_create(request: Request):
        body = await _json_body(request)
        try:
            return services.tasks.create_task(body.get("title", ""), body.get("prompt", ""), body.get("created_by") or "user")
        except TaskError as exc:
            return error_response(exc)

    @app.post("/api/tasks/{task_id}/contribute")
    async def api_task_contribute(task_id: str, request: Request):
        body = await _json_body(request)
        try:
            return services.tasks.add_contribution(task_id, body.get("agent") or "user", body.get("response", ""))
        except TaskError as exc:
            return error_response(exc)

    @app.post("/api/tasks/{task_id}/resolve")
    async def api_task_resolve(task_id: str, request: Request):
        body = await _json_body(request)
        try:
            return services.tasks.resolve_task(
                task_id,
                body.get("verdict", ""),
                save_to_brain=bool(body.get("save_to_brain", True)),
                resolved_by=body.get("resolved_by") or "user",
            )
        except TaskError as exc:
            return error_response(exc)

    @app.get("/api/war-room")
    async def api_war_list(limit: int = 20):
        return {"sessions": services.war_room.list_sessions(limit), "availability": availability().to_dict()}

    @app.get("/api/war-room/{session_id}")
    async def api_war_get(session_id: str):
        try:
            return services.war_room.get_session(session_id)
        except WarRoomError as exc:
            return error_response(exc, 404)

    @app.post("/api/war-room")
    async def api_war_run(request: Request):
        body = await _json_body(request)
        models = body.get("models") or None
        if isinstance(models, str):
            models = [m.strip() for m in models.split(",") if m.strip()]
        try:
            return await services.war_room.run(
                body.get("question", ""),
                models=models,
                mode=body.get("mode") or "auto",
                save_to_brain=bool(body.get("save_to_brain", False)),
            )
        except WarRoomError as exc:
            return error_response(exc)

    return app


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}
