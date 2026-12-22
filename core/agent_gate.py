from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.ops import OpScope, registry

WHITELIST_KEY = "agent_ops_whitelist"
GATE_KEY = "agent_ops_gate"

GATE_OFF = "off"
GATE_ADMIN = "admin"
GATE_EVERYONE = "everyone"
_VALID_GATES = (GATE_OFF, GATE_ADMIN, GATE_EVERYONE)


def is_whitelisted(op_name: str, whitelist: Optional[Dict[str, bool]]) -> bool:
    if not whitelist:
        return False
    return bool(whitelist.get(op_name, False))


def guild_gate(op: Any, gate_cfg: Optional[Dict[str, str]]) -> str:
    if gate_cfg:
        v = gate_cfg.get(op.name)
        if v in _VALID_GATES:
            return v
    return op.default_gate()


def effective_gate(op: Any, whitelist: Optional[Dict[str, bool]],
                   gate_cfg: Optional[Dict[str, str]]) -> str:
    if not is_whitelisted(op.name, whitelist):
        return GATE_OFF
    return guild_gate(op, gate_cfg)


def agent_universe(whitelist: Optional[Dict[str, bool]],
                   gate_cfg: Optional[Dict[str, str]]) -> List[str]:
    return [op.name for op in registry.ops(scope=OpScope.GUILD)
            if effective_gate(op, whitelist, gate_cfg) != GATE_OFF]


SELF_TOOLS_KEY = "ai_self_tools_enabled"


def self_tools_enabled(ctx) -> bool:
    return bool(ctx.bot.config.get_global(SELF_TOOLS_KEY, True))


def _gate_allows(ctx, gate: str) -> bool:
    from core.permissions import is_admin
    return gate == GATE_EVERYONE or (gate == GATE_ADMIN and is_admin(ctx))


def resolve_agent_tools(ctx, scopes=None) -> List[str]:
    guild = getattr(ctx, "guild", None)
    scopes = set(scopes if scopes is not None else
                 ({OpScope.GUILD, OpScope.SELF} if guild else {OpScope.SELF}))
    config = ctx.bot.config
    wl = config.get_global(WHITELIST_KEY)
    gates = config.get(guild.id, GATE_KEY) if guild else None
    names = ([name for name in agent_universe(wl, gates)
              if not guild_call_denied(ctx, name)]
             if guild and OpScope.GUILD in scopes else [])
    if OpScope.SELF in scopes and self_tools_enabled(ctx):
        for op in registry.ops(scope=OpScope.SELF):
            if op.self_call_error(ctx, {}) or not is_whitelisted(op.name, wl):
                continue
            if guild and not _gate_allows(ctx, guild_gate(op, gates)):
                continue
            names.append(op.name)
    return names


def self_call_allowed(ctx, op) -> bool:
    return op.name in resolve_agent_tools(ctx, {OpScope.SELF})


def guild_call_denied(ctx, name) -> bool:
    op = registry.get(name)
    if op is None or op.scope != OpScope.GUILD or not getattr(ctx, "guild", None):
        return True
    config = ctx.bot.config
    return not _gate_allows(ctx, effective_gate(
        op, config.get_global(WHITELIST_KEY), config.get(ctx.guild.id, GATE_KEY)))
