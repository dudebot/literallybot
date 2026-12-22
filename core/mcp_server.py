from __future__ import annotations

import asyncio
import hmac
import inspect
import ipaddress
import logging
import os
import secrets
from typing import Annotated, Any, List, Optional
from urllib.parse import urlsplit

from pydantic import Field
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from core.ops import (
    OpScope,
    Op,
    OpContext,
    ResolutionError,
    _as_int,
    registry,
    resolve_context_guild,
)

logger = logging.getLogger("core.mcp_server")

ENABLE_CONFIG_KEY = "mcp_ops_enabled"
TOKEN_CONFIG_KEY = "mcp_ops_token"
PORT_CONFIG_KEY = "mcp_ops_port"

TOKEN_ENV_VAR = "MCP_OPS_TOKEN"
PORT_ENV_VAR = "MCP_OPS_PORT"
HOST_ENV_VAR = "MCP_OPS_HOST"
TRUSTED_HOSTS_ENV_VAR = "MCP_OPS_TRUSTED_HOSTS"

DEFAULT_PORT = 8765
DEFAULT_HOST = "127.0.0.1"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")

DEFAULT_SERVER_NAME = "discord-ops"

_JSON_TYPE_TO_PY = {"integer": int, "string": str, "boolean": bool,
                    "array": List[str]}


def exposed_ops() -> List[str]:
    return [op.name for op in registry.ops() if op.scope != OpScope.SELF]


def resolve_mcp_tools(config) -> List[str]:
    universe = exposed_ops()
    if config is None:
        return universe
    configured = config.get_global("mcp_tools_enabled")
    if configured is None:
        return universe
    live = set(universe)
    return [n for n in configured if n in live]


class BotUnavailableError(RuntimeError):
    pass


def _require_bot(bot: Any) -> Any:
    if bot is None:
        raise BotUnavailableError(
            "No live discord.py bot attached to this MCP server instance."
        )
    return bot


def _build_context(bot: Any, actor_id: int, guild: Any) -> OpContext:
    author: Any = None
    if guild is not None:
        author = guild.get_member(actor_id)
    if author is None:
        class _Author:
            def __init__(self, user_id: int):
                self.id = user_id
        author = _Author(actor_id)
    return OpContext(bot=bot, author=author, guild=guild)


def _make_mcp_tool(bot: Any, op: Op):
    if op.scope == OpScope.SELF:
        raise ValueError("SELF tools are unavailable through MCP.")

    async def tool_fn(**raw) -> dict:
        current = registry.get(op.name)
        if op.scope == OpScope.SELF or (current is not None and current.scope == OpScope.SELF):
            raise BotUnavailableError("SELF tools are unavailable through MCP.")
        if registry.get(op.name) is not op:
            raise BotUnavailableError(
                f"Op '{op.name}' was re-registered after this MCP surface "
                "was built. Restart the bot to rebuild the tool surface.")
        live_bot = _require_bot(bot)
        actor_id = _as_int(raw.pop("actor_id"), "actor_id")

        try:
            guild = await resolve_context_guild(live_bot, raw, None)
        except ResolutionError as exc:
            raise BotUnavailableError(str(exc)) from exc

        ctx = _build_context(live_bot, actor_id, guild)

        result = await registry.call_ids(op.name, ctx, **raw)

        return op.result_payload(result)

    parameters = []
    annotations = {}
    for wp in op.wire_params():
        py_type: Any = _JSON_TYPE_TO_PY[wp.json_type]
        if not wp.required and wp.default is None:
            py_type = Optional[py_type]
        annotation = (
            Annotated[py_type, Field(description=wp.description)]
            if wp.description else py_type
        )
        default = (
            inspect.Parameter.empty if wp.required and wp.default is None
            else wp.default
        )
        parameters.append(inspect.Parameter(
            wp.name, inspect.Parameter.KEYWORD_ONLY,
            annotation=annotation, default=default,
        ))
        annotations[wp.name] = annotation

    actor_annotation = Annotated[str, Field(
        description="Discord user id on whose behalf this call is made "
                    "(used for visibility checks and audit context). Decimal string."
    )]
    parameters.append(inspect.Parameter(
        "actor_id", inspect.Parameter.KEYWORD_ONLY, annotation=actor_annotation,
    ))
    annotations["actor_id"] = actor_annotation

    parameters.sort(key=lambda p: p.default is not inspect.Parameter.empty)

    tool_fn.__name__ = op.name
    tool_fn.__doc__ = op.description
    tool_fn.__signature__ = inspect.Signature(parameters)
    tool_fn.__annotations__ = annotations
    return tool_fn


def _server_name(bot: Any) -> str:
    user = getattr(bot, "user", None) if bot is not None else None
    if user is None:
        return DEFAULT_SERVER_NAME
    raw = getattr(user, "name", None) or str(user)
    slug = "".join(c if (c.isalnum() or c in "-_") else "-"
                   for c in raw.strip().lower()).strip("-")
    return f"{slug}-ops" if slug else DEFAULT_SERVER_NAME


def build_server(bot: Any = None, *, name: Optional[str] = None,
                 host: str = DEFAULT_HOST) -> MCPServer:
    op_names = resolve_mcp_tools(
        getattr(bot, "config", None) if bot is not None else None)

    server_name = name or _server_name(bot)
    bind = resolve_host(host)
    mcp = MCPServer(
        name=server_name,
        instructions=(
            f"Ops-registry bridge for the Discord bot '{server_name}'. Exposes a "
            "subset of the bot's ops registry as MCP tools: "
            + ", ".join(op_names) + ". "
            "Access is controlled by this authenticated MCP operator surface and "
            "its enabled-tool list. Tools are raw primitives: "
            "every guild the bot is in is reachable."
        ),
    )

    for op_name in op_names:
        op = registry.require(op_name)
        mcp.add_tool(_make_mcp_tool(bot, op),
                     name=op.name, description=op.description)

    mcp._lb_bind = bind
    return mcp


def http_app(mcp: MCPServer) -> Starlette:
    bind = getattr(mcp, "_lb_bind", DEFAULT_HOST)
    return mcp.streamable_http_app(
        host=bind, transport_security=transport_security_for(bind))


class BearerTokenMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str):
        super().__init__(app)
        if not token:
            raise ValueError(
                f"BearerTokenMiddleware requires a non-empty token "
                f"(global config '{TOKEN_CONFIG_KEY}' or {TOKEN_ENV_VAR})."
            )
        self._token = token

    async def dispatch(self, request: Request, call_next):
        header = request.headers.get("authorization", "")
        scheme, _, presented = header.partition(" ")
        if scheme.lower() != "bearer" or not presented:
            return JSONResponse(
                {"error": "missing or malformed Authorization header; expected 'Bearer <token>'"},
                status_code=401,
            )
        if not hmac.compare_digest(presented, self._token):
            return JSONResponse({"error": "invalid token"}, status_code=401)
        return await call_next(request)


def wrap_with_auth(app: Starlette, token: str) -> Starlette:
    app.add_middleware(BearerTokenMiddleware, token=token)
    return app


def is_enabled(config: Any) -> bool:
    return bool(config.get_global(ENABLE_CONFIG_KEY, False))


def load_token(config: Any) -> str:
    token = (config.get_global(TOKEN_CONFIG_KEY) or "").strip()
    if token:
        return token
    token = os.environ.get(TOKEN_ENV_VAR, "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(32)
    config.set_global(TOKEN_CONFIG_KEY, token)
    logger.warning(
        "No MCP ops auth token was configured; generated one and stored it "
        "in global config under '%s' (configs/global.json). Read it from "
        "there to connect a client. The value is deliberately not logged.",
        TOKEN_CONFIG_KEY,
    )
    return token


def load_port(config: Any) -> int:
    raw = config.get_global(PORT_CONFIG_KEY)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = os.environ.get(PORT_ENV_VAR, "").strip() or DEFAULT_PORT
    try:
        port = int(raw)
    except (TypeError, ValueError):
        raise RuntimeError(
            f"MCP ops port {raw!r} is not an integer (global config "
            f"'{PORT_CONFIG_KEY}' / {PORT_ENV_VAR})."
        ) from None
    if not (1 <= port <= 65535):
        raise RuntimeError(f"MCP ops port {port} is out of range (1-65535).")
    return port


def resolve_host(raw: Optional[str] = None) -> str:
    if raw is None:
        raw = os.environ.get(HOST_ENV_VAR, "")
    text = (raw or "").strip()
    if not text:
        return DEFAULT_HOST
    if text.lower() == "localhost":
        return "localhost"
    bare = text[1:-1] if text.startswith("[") and text.endswith("]") else text
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        raise RuntimeError(
            f"{HOST_ENV_VAR}={raw!r} is not an IP address, localhost, "
            f"0.0.0.0, or ::. Unset {HOST_ENV_VAR} to keep {DEFAULT_HOST}."
        ) from None
    if ip.is_multicast:
        raise RuntimeError(f"{HOST_ENV_VAR}={raw!r} is a multicast address.")
    return str(ip)


def host_is_loopback(host: str) -> bool:
    if (host or "").strip().lower() == "localhost":
        return True
    try:
        return bool(ipaddress.ip_address(host).is_loopback)
    except ValueError:
        return False


def _is_wildcard(host: str) -> bool:
    try:
        return bool(ipaddress.ip_address(host).is_unspecified)
    except ValueError:
        return False


def _client_host(value: str) -> str:
    text = value.strip()
    bare = text[1:-1] if text.startswith("[") and text.endswith("]") else text
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        parsed = urlsplit(text if "://" in text else f"//{text}")
        if (
            not parsed.hostname
            or parsed.username
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or "*" in parsed.hostname
            or (parsed.scheme and parsed.scheme not in {"http", "https"})
        ):
            raise RuntimeError(
                f"{TRUSTED_HOSTS_ENV_VAR} entry {value!r} is not a host. "
                "Use a comma-separated list of IPs or hostnames."
            ) from None
        return parsed.hostname
    if isinstance(ip, ipaddress.IPv6Address):
        return f"[{ip}]"
    return str(ip)


def _trusted_hosts() -> List[str]:
    raw = os.environ.get(TRUSTED_HOSTS_ENV_VAR, "")
    return [part.strip() for part in raw.split(",") if part.strip()]


def transport_security_for(bind: str) -> TransportSecuritySettings:
    names = list(_LOOPBACK_HOSTS)
    if _is_wildcard(bind):
        trusted = _trusted_hosts()
        if not trusted:
            raise RuntimeError(
                f"{HOST_ENV_VAR}={bind} needs {TRUSTED_HOSTS_ENV_VAR} set to "
                "the IP addresses or hostnames clients send in Host "
                "(comma-separated). The wildcard is not itself a Host value."
            )
        for item in trusted:
            token = _client_host(item)
            if token not in names:
                names.append(token)
    else:
        token = _client_host(bind)
        if token not in names:
            names.append(token)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[f"{name}:*" for name in names],
        allowed_origins=[f"http://{name}:*" for name in names],
    )


def _load_settings(config: Any) -> "tuple[str, int, str]":
    host = resolve_host()
    transport_security_for(host)
    return load_token(config), load_port(config), host


async def serve(bot: Any, *, port: int, token: str,
                host: Optional[str] = None, name: Optional[str] = None) -> None:
    import contextlib

    import uvicorn

    class _NoSignalCaptureServer(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            yield

    bind = resolve_host() if host is None else resolve_host(host)
    if not token:
        raise ValueError(
            f"serve() requires a non-empty auth token (global config "
            f"'{TOKEN_CONFIG_KEY}' or {TOKEN_ENV_VAR})."
        )
    mcp = build_server(bot=bot, name=name, host=bind)
    app = wrap_with_auth(http_app(mcp), token)
    config = uvicorn.Config(app, host=bind, port=port, log_level="info")
    server = _NoSignalCaptureServer(config)
    if host_is_loopback(bind):
        logger.warning(
            "Starting MCP ops server on %s:%s — auth REQUIRED (Bearer "
            "token), loopback bind, DNS-rebinding protection on, "
            "unrestricted guild reach. Every tool call runs as a live, "
            "authenticated Discord bot action.",
            bind, port,
        )
    else:
        logger.warning(
            "MCP ops server BINDING OFF LOOPBACK on %s:%s. Bearer auth is "
            "mandatory, but any bearer holder can supply actor_id and run "
            "ops as that actor. DNS-rebinding protection stays on. Do not "
            "publish this port.",
            bind, port,
        )
    try:
        await server.serve()
    except SystemExit as exc:
        raise RuntimeError(
            f"MCP ops server failed to start on {bind}:{port} "
            f"(see the uvicorn error above; is the port already in use?)") from exc


def maybe_start_in_bot(bot: Any) -> Optional[asyncio.Task]:
    if not is_enabled(bot.config):
        return None
    try:
        token, port, host = _load_settings(bot.config)
    except RuntimeError as exc:
        logger.error("MCP ops server NOT started: %s", exc)
        return None
    task = asyncio.get_running_loop().create_task(
        serve(bot, port=port, token=token, host=host),
        name="mcp-ops-server",
    )

    def _report_death(t: asyncio.Task) -> None:
        if not t.cancelled() and t.exception() is not None:
            logger.error("MCP ops server task DIED: %r", t.exception(),
                         exc_info=t.exception())

    task.add_done_callback(_report_death)
    return task
