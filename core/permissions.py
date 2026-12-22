from typing import Any, List, Union


def _actor(ctx_or_interaction: Any) -> Any:
    author = getattr(ctx_or_interaction, "author", None)
    if author is not None:
        return author
    return getattr(ctx_or_interaction, "user", None)


def _bot_of(ctx_or_interaction: Any) -> Any:
    bot = getattr(ctx_or_interaction, "bot", None)
    if bot is not None:
        return bot
    return getattr(ctx_or_interaction, "client", None)


def _normalize_superadmins_list(config) -> List[int]:
    superadmins = config.get(None, "superadmins", scope="global") or []
    changed = False
    if not isinstance(superadmins, list):
        superadmins = [superadmins]
        changed = True
    norm = []
    for item in superadmins:
        try:
            norm.append(int(item))
        except Exception:
            continue
    if changed or norm != superadmins:
        config.set(None, "superadmins", norm, scope="global")
    return norm


def get_superadmins(config) -> List[int]:
    return _normalize_superadmins_list(config)


def is_superadmin(config_or_ctx: Any, user_id: Union[int, None] = None) -> bool:
    if user_id is None:
        ctx = config_or_ctx
        bot = _bot_of(ctx)
        if bot is None:
            return False
        config = getattr(bot, "config", None)
        if config is None:
            return False
        actor = _actor(ctx)
        if actor is None:
            return False
        bot_user = getattr(bot, "user", None)
        if bot_user is not None and actor.id == bot_user.id:
            return False
        return actor.id in get_superadmins(config)
    else:
        config = config_or_ctx
        return int(user_id) in get_superadmins(config)


def is_admin(config_or_ctx: Any, maybe_ctx: Any = None) -> bool:
    if maybe_ctx is None:
        ctx = config_or_ctx
        bot = _bot_of(ctx)
        if bot is None:
            return False
        config = getattr(bot, "config", None)
        if config is None:
            return False
    else:
        config = config_or_ctx
        ctx = maybe_ctx

    actor = _actor(ctx)
    if actor is None:
        return False

    bot = _bot_of(ctx)
    bot_user = getattr(bot, "user", None)
    if bot_user is not None and actor.id == bot_user.id:
        return False

    if is_superadmin(config, actor.id):
        return True

    if ctx.guild is None:
        return False

    admins = config.get(ctx, "admins", [])
    if actor.id in (admins or []):
        return True

    if getattr(getattr(actor, "guild_permissions", None), "administrator", False):
        return True

    if actor == getattr(ctx.guild, "owner", None):
        return True

    return False


GATE_ADMIN = "admin"
GATE_SUPERADMIN = "superadmin"
is_admin.__gate__ = GATE_ADMIN
is_superadmin.__gate__ = GATE_SUPERADMIN


def gate_of(check) -> Union[str, None]:
    return getattr(check, "__gate__", None)
