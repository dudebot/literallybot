# Cog Development Guide

How to write a custom cog: start from the template below, then read the
sections it points to.

## Quick start: a complete cog

Save this as `cogs/greeter.py` and restart the bot. Its cog ID is `greeter`
(the file name). It has one command for everyone, one bot-admin command with a
slash twin, one superadmin command, per-server config, and one op that shares
the command's service method.

```python
"""Greeter: posts a per-server greeting. A template for new cogs."""
import discord
from discord import app_commands
from discord.ext import commands

from core.ops import OpParam, OpScope, ParamKind, op
from core.panels import panel_slash_pin
from core.permissions import is_admin, is_superadmin

FALLBACK_GREETING = "Hello, {name}!"
MAX_GREETING = 200


class Greeter(commands.Cog):
    """Greets members with a message each server can change."""

    def __init__(self, bot):
        self.bot = bot

    # --- services: plain objects in, plain data out, no replies -----------

    def _greeting_for(self, guild_id: int) -> str:
        default = self.bot.config.get_global("greeter_default", FALLBACK_GREETING)
        return self.bot.config.get(guild_id, "greeter_message", default)

    def _set_greeting(self, guild_id: int, text: str) -> str:
        text = (text or "").strip()
        if not text or len(text) > MAX_GREETING:
            raise ValueError(f"Greeting must be 1-{MAX_GREETING} characters.")
        self.bot.config.set(guild_id, "greeter_message", text)
        return text

    async def _greet(self, channel, member) -> dict:
        text = self._greeting_for(channel.guild.id).replace("{name}", member.display_name)
        message = await channel.send(text)
        return {"status": "sent", "message_id": str(message.id)}

    # --- everyone ----------------------------------------------------------

    @commands.command(name="greet")
    @commands.guild_only()
    async def greet(self, ctx):
        """Greet yourself with this server's greeting."""
        await self._greet(ctx.channel, ctx.author)

    # --- bot admins: hidden prefix command + guild-only slash twin ---------

    @commands.command(name="setgreeting", hidden=True)
    @commands.guild_only()
    @commands.check(is_admin)
    async def setgreeting(self, ctx, *, text: str = None):
        """Set this server's greeting. {name} becomes the member's name."""
        try:
            saved = self._set_greeting(ctx.guild.id, text)
        except ValueError as error:
            await ctx.send(f"{error} Usage: `{ctx.prefix}setgreeting <text>`")
            return
        await ctx.send(f"Greeting set: {saved}")

    @app_commands.command(name="setgreeting", description="Set this server's greeting")
    @app_commands.guild_only()
    @panel_slash_pin()
    @app_commands.check(is_admin)
    @app_commands.describe(text="Greeting text; {name} becomes the member's name")
    async def setgreeting_slash(self, interaction: discord.Interaction, text: str):
        try:
            saved = self._set_greeting(interaction.guild.id, text)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        await interaction.response.send_message(f"Greeting set: {saved}", ephemeral=True)

    # --- superadmin (bot operator) -----------------------------------------

    @commands.command(name="greeterdefault", hidden=True)
    @commands.check(is_superadmin)
    async def greeterdefault(self, ctx, *, text: str = None):
        """Set the greeting used by servers that have not set their own."""
        text = (text or "").strip()
        if not text or len(text) > MAX_GREETING:
            await ctx.send(f"Usage: `{ctx.prefix}greeterdefault <text>` (1-{MAX_GREETING} characters)")
            return
        self.bot.config.set_global("greeter_default", text)
        await ctx.send(f"Default greeting set: {text}")

    # --- op: the same service, callable by the chat agent and MCP ----------

    @op("greet_member",
        "Post this server's greeting for a member in a channel. "
        "Returns the id of the message it sent.",
        params=[OpParam("channel", ParamKind.CHANNEL, "Channel to post in."),
                OpParam("member", ParamKind.MEMBER, "Member to greet.")],
        scope=OpScope.GUILD, group="greeter", group_label="Greeter")
    async def op_greet_member(self, ctx, channel, member) -> dict:
        return await self._greet(channel, member)


async def setup(bot):
    await bot.add_cog(Greeter(bot))
```

What each part does:

- **Access levels.** A command with no check is for everyone.
  `@commands.check(is_admin)` (prefix) or `@app_commands.check(is_admin)`
  (slash) limits it to bot admins; `is_superadmin` limits it to the bot's
  operator. One decorator line is the whole gate. See
  [Permission Management](#permission-management).
- **Slash twin.** `@panel_slash_pin()` only hides the slash command from
  members without Manage Messages. It is visibility, not authorization: the
  `@app_commands.check` line is the gate.
- **Config.** `self.bot.config.get(guild_id, key, default)` and
  `.set(guild_id, key, value)` are per-server; `get_global` / `set_global` are
  bot-wide. Add new keys to the [key registry](config-system.md#key-registry).
- **Op.** `greet_member` and `!greet` call the same `_greet` service. The op
  declares no permission level and is off until the superadmin whitelists it
  and a server admin sets it to Admin or Everyone in `/aisettings`
  ([enabling cog tools](config-system.md#enabling-cog-tools)).
- **Errors.** Validate input in the command body and reply with usage; let
  unexpected exceptions reach the [central error handler](error-handling.md).

To turn the cog off without deleting it, add `greeter` to `disabled_cogs`
(see [Disabling Cogs Per Deployment](#disabling-cogs-per-deployment)).

## Cog Architecture Overview

### Feature ownership and recovery

All feature cogs live directly in `cogs/`. Each owns its prefix/slash commands,
listeners, background tasks, views, and behavioral `@op` adapters. Shared
headless implementations and state live in `core/`; a private helper used only
inside one cog may remain there.

`core/cog_discovery.py` owns discovery and recovery protection. Its
`PROTECTED_COGS` mapping names `control` (configuration, enable/disable and
restart) and `admin` (ownership recovery and administrator management), with
explicit reasons. Loader and operator controls consult the same policy. New
cogs are disableable by default; adding protection needs a recovery reason.
Protection does not depend on a folder, decorator, or imported cog class.

`list_cog_modules(config=None)` discovers public Python modules directly in
`cogs/`, with protected cogs first. With a Config it filters `disabled_cogs`
**before importing feature modules**, so disabled optional dependencies and
import side effects cannot interfere with startup. Without Config it includes
disabled modules for operator listings. Stable bare IDs survive folder moves;
`cog_name` also accepts current and historical qualified module names.

The optional `error_handler` cog owns `/logsettings`; mandatory error handling
is wired independently by `bot.py` through `core/error_handler.py`.

### Enforced ownership boundaries

`tests/test_architecture.py` parses runtime Python with the standard-library AST.
It rejects core-to-cog and cog-to-cog imports, including aliases and relative
imports. Cog classes, Discord command/listener/task declarations, and behavioral
`@op` adapters must live in `cogs/`; behavioral ops must decorate Cog methods.
Use a shared `core/` service when two features need the same behavior.

This does not ban Discord SDK imports in shared message or panel helpers, raw
`registry.op` API primitives, or composition-root event wiring in `bot.py`. The
checks cover static imports and declarations; runtime lookups and dynamically
constructed imports still need code review.

## Command Development

See the [decorator reference](decorators.md) for the complete `@...` inventory
and standard command/check stacks.

Command mechanics (arguments, aliases, converters) are discord.py's territory —
see the [discord.py commands docs](https://discordpy.readthedocs.io/en/stable/ext/commands/commands.html).
The one repo rule: unhandled errors are automatically logged to Discord channels
via the global error handler, and for user input validation you parse arguments
yourself rather than relying on discord.py converters — see
[error-handling.md](error-handling.md).

## Configuration Integration

### Basic Config Usage

Read settings where they are consumed; write settings in the authorized editor
that owns them. For example, inside an admin-checked, guild-only AI settings
callback (including a fresh permission check on submission):

```python
enabled = self.bot.config.get(interaction, "ai_enabled", True)
self.bot.config.set(interaction, "ai_enabled", not enabled)
```

The Config store does not authorize its callers. Do not add another public
setter for an existing panel's keys or enable your own ops during cog startup.
See [tool activation](config-system.md#enabling-cog-tools) for the stored JSON
and the operator workflow.

### Managing Lists and Arrays

For an illustrative guild-scoped list, inside its authorized settings handler:

```python
favorites = list(self.bot.config.get(ctx, "favorites", []))
if item not in favorites:
    favorites.append(item)
    self.bot.config.set(ctx, "favorites", favorites)
```

`favorites` is an example key, not a shipped feature. Require a guild before
guild-scoped writes: a DM context falls back to global storage. Copying a list
avoids mutating the stored value before `set`; a get/copy/set sequence is not
an atomic transaction across concurrent writers.

## Permission Management

Commands have three access levels, decided by the bot:

- **Everyone** — no check.
- **Bot admin** — `core.permissions.is_admin`: listed in the guild's `admins`
  config (`!claimadmin` / `!addadmin`), a Discord Administrator, the guild
  owner, or a superadmin.
- **Superadmin** — `core.permissions.is_superadmin`: listed in `superadmins` in
  the global config. This is the bot's operator.

The decorator decides, in one line. discord.py has two command systems, so the
same predicate takes two wrappers. Do not invent a third. The
[template](#quick-start-a-complete-cog) shows all three levels.

- Prefix: `@commands.check(is_admin)` or `@commands.check(is_superadmin)`.
- Slash: `@app_commands.check(is_admin)` or `@app_commands.check(is_superadmin)`.
- Gated slash also sets `guild_only` (never in DMs) and `@panel_slash_pin()`,
  which hides the command from members without Manage Messages in Discord's
  picker. That is visibility, not authorization; the check is the gate. A bot
  admin or superadmin without Manage Messages in that guild still has the
  prefix twin.
- `/help` lists a command only if the invoker could run it, by reading the
  decorator (`__gate__` on `is_admin` / `is_superadmin`). A body
  `if not is_admin(...)` is defense in depth, not the gate — `/help`
  cannot see it.
- Bootstrap only: `!claimsuper` / `!claimadmin` have no decorator
  (verified application owner on empty list / Discord-admin-once). Everything else uses the decorator.
- Never `@commands.has_permissions(administrator=True)` as the bot's admin
  concept. That is Discord's bit, caused a real lockout, and is not
  `is_admin`.

The permission model itself (who is an admin, the escalation guards) lives
in [security.md](security.md).

## Registering ops from a cog

An **op** is one atomic Discord-affecting capability, declared once in the ops
registry (`core/ops.py`) with its typed parameters and behavior.
Every frontend — the in-chat agent loop, the MCP server, the `!aisettings`
panel — is *generated* from those declarations. Registering an op makes it
available for selection without frontend code; the configured exposure gates
decide whether a frontend actually offers it. Registration must not change
those settings.

Two kinds share the registry: **API primitives** (raw Discord actions, declared
inline in `core/ops.py`) and **behavioral primitives** (what YOU are writing
here — a capability with the bot's own intelligence behind it, like wiring up
an emoji role toggle). The declaration shape and calling convention are
identical; only the registration path differs.

Register an op when the capability is something an agent or an external
operator should be able to *invoke*. Keep it a plain command when it is a piece
of interactive UI (a panel, a modal flow, a paginated browser).

### The service-function pattern (required)

**Factor the logic so both the command and the op call it.** Never expose an
interaction handler as an op.

A command handler and an op have incompatible contracts: the command handler
owns presentation (it sends replies, edits panels, answers an
`Interaction` exactly once), while an op returns plain data describing its
declared action. Calling a command handler from an op couples the action to
that command's UI and may produce duplicate replies. An `Interaction`-typed
handler also requires an interaction that a headless caller does not have.

So the logic goes in a third place both can call:

```python
class SetRole(commands.Cog):

    # --- services ---------------------------------------------------------
    # Headless logic shared by the slash commands and the cog ops. These take
    # plain Discord objects, return plain data, and never touch an Interaction
    # or send anything — the caller presents the outcome.

    async def _add_toggle(self, guild, channel, message_id: int, emoji: str,
                          role, replace_existing: bool = False) -> dict:
        ...
        return {"status": "created", "emoji": emoji_str,
                "message_id": message_id, "role_id": role.id}
```

Three rules for a service function:

1. **Plain objects in, plain data out.** Discord objects (`Guild`, `Member`,
   `Role`, channel) and scalars in; a JSON-serializable `dict` out.
2. **Separate action from presentation.** No `ctx.send` confirmation or
   `interaction.response` in a shared service. If sending is the declared
   action (for example `post_media`), the service may send the requested
   attachment to the target channel and return the resulting message ID.
   The frontend decides whether to add a confirmation; it must not repeat
   the action.
3. **Failures are raises or status fields, not messages.** Raise
   `RuntimeError` with a caller-presentable message for a hard failure; use a
   `status` field for expected outcomes the caller must branch on (`"created"`
   vs `"exists"` vs `"unchanged"`). The registry turns a raise into
   `OpResult(ok=False, error=...)` for every frontend identically.

### Composing cogs

Cogs never consume each other. No cog imports another cog's module, and no cog
calls `bot.get_cog("Other")` to reach another cog's methods — the cog-to-cog
dependency graph is empty by construction, and keeping it empty is what makes
disabling any cog safe: `disabled_cogs` can drop any optional cog without
stranding a caller.

When two cogs need the same capability, the capability belongs to neither cog:
it lives in a shared headless module in `core/`, and each cog owns its adapters
onto it. For example, `core/points.py` owns balance storage and plain get/add/set
helpers; `cogs/points.py` owns the commands and all three points ops. Keeping
balances available to other features does not keep Points tools registered when
Points is disabled. This is the service-function pattern one level up.

The one legitimate `get_cog()` call inside a cog is fetching **its own**
instance from a detached `View` callback, where discord.py hands the callback
no cog reference. Fetching a *different* cog is the line not to cross.

There is deliberately **no dependency system** behind the `!cogs` panel — no
"cog X requires cog Y" metadata, no load ordering. With zero edges in the
graph there is nothing for it to enforce, and the cog set is fixed at boot
(#86), so there is no runtime unload to protect against either. Don't build
one until a real cog-to-cog edge exists — and before creating that edge,
prefer moving the shared capability into a headless module instead.

### Declaring the op

Import the module-level `op` decorator from `core.ops` and decorate an **async**
method on the owning cog. The decorator only *attaches* a spec to the method;
it does not touch the registry at import time. Shared `core/` services do not
register behavioral tools themselves.

```python
from core.ops import OpParam, OpScope, ParamKind, op


def _serialize_toggle(result: dict) -> dict:
    """Adapt the result for the frontend. Snowflakes go out as STRINGS:
    ids exceed 2**53 and would round in JSON transit, reporting the wrong
    message or role."""
    payload = {"status": result["status"], "emoji": result["emoji"],
               "message_id": str(result["message_id"]),
               "role_id": str(result["role_id"])}
    if result.get("old_role_id") is not None:
        payload["old_role_id"] = str(result["old_role_id"])
    return payload


class SetRole(commands.Cog):

    @op(
        "add_emoji_role_toggle",
        "Add an emoji role toggle: reacting to the given message with the "
        "given emoji grants or removes the role. If that emoji on that "
        "message already toggles a different role, nothing is written unless "
        "replace_existing is true.",
        params=[
            OpParam("channel", ParamKind.CHANNEL,
                    "Channel containing the target message."),
            OpParam("message_id", ParamKind.SNOWFLAKE,
                    "Message users react to."),
            OpParam("emoji", ParamKind.STRING,
                    "Emoji to react with: a unicode character, or "
                    "'<:name:id>' for a custom emoji."),
            OpParam("role", ParamKind.ROLE, "Role the reaction toggles."),
            OpParam("replace_existing", ParamKind.BOOLEAN,
                    "Retarget the emoji if it already toggles a different role.",
                    required=False, default=False),
        ],
        serialize=_serialize_toggle,
        agent_guidance=(
            "Check the returned status: 'exists' means a different role is "
            "already bound and NOTHING was written — report the conflict to "
            "the user rather than silently retrying with replace_existing."),
        scope=OpScope.GUILD,
        group="role-automation",
    )
    async def op_add_emoji_role_toggle(self, ctx, channel, message_id: int,
                                       emoji: str, role,
                                       replace_existing: bool = False) -> dict:
        guild = getattr(channel, "guild", None)
        if guild is None:
            raise ValueError("add_emoji_role_toggle requires a guild channel.")
        return await self._add_toggle(guild, channel, int(message_id), emoji,
                                      role, replace_existing=bool(replace_existing))
```

The op impl is a thin adapter: validate, coerce, delegate to the service.

> **`serialize` and `agent_guidance` are a pair.** Guidance that tells the
> model to branch on a field (`"'exists' means nothing was written"`) is
> unfollowable unless the serializer actually ships that field. If you write
> one, review the other. When a consequential regression warrants a test,
> assert the frontend result through `op.result_payload(...)`. Do not create
> a payload test for every op; follow the [test retention rules](testing.md).

#### The fields

| Field | What it does |
|-------|--------------|
| **name** | Unique registry-wide (core ops included). A collision fails the whole cog's batch — pick something specific. This is the literal tool name a model sees. |
| **description** | Written *for a model*, not a changelog. State what it does, what it returns, and what it does **not** do — and when the excluded action is another op's job, name that op instead of asserting nonexistence (descriptions claiming a sibling "is not an op" go stale the day it ships). |
| **params** | Typed `OpParam`s. The registry generates the JSON schema *and* resolves Discord entities from ids — see the kinds below. |
| **scope** | `OpScope.GUILD` / `DM` / `GLOBAL` / `SELF`. See below; this is a safety boundary, not a label. |
| **group** | Kebab-case id for the panel section. Core primitives use an `OP_GROUPS` key in `core/ops.py`. Cog ops pass any id plus optional `group_label`; the live registry learns the group when the op registers. Do not add cog groups to `OP_GROUPS`. Each group must stay under Discord's 25-option select cap. |
| **agent_guidance** | Optional. When and how the in-chat agent should use the tool, and non-obvious result semantics ("status 'exists' means nothing was written"). Appended to `description` in the agent's tool definition; a short worked example belongs here when the arguments are not obvious. MCP clients get `description` only. |
| **serialize** | Callable adapting a return value to a JSON-safe dict. Without one, dict results pass through unchanged; other results become `{}`. Use it when objects or IDs need conversion. |
| **sequential** | `True` makes the provider loop run this tool's calls one at a time (two writes in one turn do not race). Not a storage transaction. |
| **group_label** | `@op` only. Display label for a new cog group. |
| **confirm_everyone** | `True` makes the `/aisettings` Server tab ask the admin to type YES before this op is first set to Everyone. Use it for ops that let a member spend the bot's permissions to gain access or do lasting damage. It is a settings-panel prompt only: never checked at call time, never sent to the model, and not a security boundary. |

There is no permission field. An op's access is configuration only: the
superadmin's `agent_ops_whitelist`, then the guild's Off / Admin / Everyone
choice in `/aisettings`. Do not describe access tiers in `description` or
`agent_guidance`.

There is deliberately **no `origin` parameter**. Origin is stamped by the
registration *path* (`'core'` for `core/ops.py`'s inline registrations,
`'cog'` for this one), so a cog cannot claim to be an API primitive.

#### Choosing `scope`

`scope` answers *where the op acts*, and it is what makes each frontend's
universe derivable instead of hand-listed:

- **`OpScope.GUILD`** — acts on or inside a guild (channels, members, roles,
  emojis). The in-guild agent universe is selected from this set, queried live,
  then narrowed by the configured exposure gates.
  This is what almost every cog op should be.
- **`OpScope.SELF`** — acts only for `ctx.author`, the non-bot invoker.
  Declare payloads only (STRING, INTEGER, BOOLEAN, STRING_LIST); never a user,
  actor, owner, subject, target, entity, snowflake or INTERNAL parameter. The
  one exception is a single optional `SELF_USER` parameter (see below).
  Both dispatch paths reject missing/bot actors and unexpected arguments.
  MCP excludes/refuses this scope. Exposure requires the shared whitelist
  and SELF switches, plus the guild gate for public use.
- **`OpScope.DM`** — acts on a one-to-one DM conversation, no guild involved.
  Never offered to the guild-confined agent loop.
- **`OpScope.GLOBAL`** — acts on the bot itself across guilds (`list_guilds`).
  Also never offered to the agent loop.

Declaring `GUILD` is what puts your op in front of a guild's members, so an op
that can reach outside the invoking guild must not claim it.

#### Param kinds

Discord entities travel as **ids on the wire** and are resolved to live objects
before your impl runs, with guild confinement applied. Snowflakes are carried as
decimal *strings* (they exceed 2**53 and would round as JSON numbers).

| Kind | Wire param | Your impl receives |
|------|-----------|--------------------|
| `CHANNEL` | `channel_id` | channel object |
| `MESSAGE` | `channel_id` + `message_id` | `discord.Message` |
| `MEMBER` / `USER` | `user_id` | `Member` / `User` |
| `ROLE` | `role_id` | `discord.Role` |
| `GUILD` | `guild_id` | `discord.Guild` |
| `STRING`, `INTEGER`, `BOOLEAN` | same name | the scalar |
| `SNOWFLAKE` | same name (string) | an id you handle yourself — *not* resolved |
| `INTERNAL` | never on the wire | only object-based callers pass it |
| `SELF_USER` | `user_id`, optional | the invoker when omitted; another `Member` only when an admin names someone in this guild. Checked on both dispatch paths. SELF ops only; such an op is a **User** tool in /aisettings (Extra → User). |

In the chat agent, `guild_id` is left out of every tool schema
(`Op.to_json_schema(in_guild=True)`). A required `GUILD` param then resolves
to the invoking guild; an optional one arrives as `None`, so fall back to
`ctx.guild` in the impl. MCP schemas keep `guild_id`. `INTERNAL` params are never on the wire,
and an id-based call that supplies one is rejected.

`OpParam(..., host_path=True)` marks a string that is a path on the bot's
host. In chat, such a path must be inside the guild's media library
(`media/<guild_id>/`) or the emoji download folder (`media/tmp/`); anything
else is refused before the op runs (`core.ops.chat_host_path_error`, called
from `core/agent_loop.py`). MCP calls are not confined. Mark every parameter
that names a host file.

#### Example: a SELF user tool

A pair of note tools that let the agent remember things about the person it
talks to. Both are SELF ops with one optional `SELF_USER` parameter, so each
acts on the invoker unless an admin names another member of the same guild.

```python
from datetime import datetime, timezone

from core.ops import OpParam, OpScope, ParamKind, op


class Notes(commands.Cog):
    @op('read_notes',
        'Read the notes kept about a person, oldest first. Each note has a date.',
        params=[OpParam('user', ParamKind.SELF_USER, required=False)],
        scope=OpScope.SELF, group='notes', group_label='Notes')
    async def op_read_notes(self, ctx, user):
        return {'notes': self.bot.config.get_user(user, 'notes', [])}

    @op('write_note',
        'Save one short note about a person, in your own words. They can read '
        'and delete every note.',
        params=[OpParam('text', ParamKind.STRING, 'The note, at most 200 characters.'),
                OpParam('user', ParamKind.SELF_USER, required=False)],
        agent_guidance=(
            'Call it when they ask you to remember something. Saying you noted '
            'it saves nothing; only this call does.'),
        scope=OpScope.SELF, group='notes', group_label='Notes', sequential=True)
    async def op_write_note(self, ctx, text, user):
        notes = self.bot.config.get_user(user, 'notes', [])
        stamp = datetime.now(timezone.utc).date().isoformat()
        self.bot.config.set_user(user, 'notes', [*notes, {'at': stamp, 'text': text[:200]}])
        return {'saved': True}
```

- The model sees each tool as `name`, then `description` followed by
  `agent_guidance`, then the argument schema. Put when to call it in
  `agent_guidance`, with a short example when the arguments are not obvious.
- `SELF_USER` without a description gets a default telling the model to leave
  `user_id` out for the person talking to it.
- `sequential=True` keeps two writes in one turn from racing.
- The tools stay off until a super-admin whitelists them, `ai_self_tools_enabled`
  is on, and a guild admin opens them in /aisettings. They then show under
  Extra → User.

### Lifecycle

You do not call the registry yourself. `LiterallyBot.add_cog` /
`remove_cog` (in `bot.py`) wrap the discord.py cog lifecycle:

- **On load** — `registry.register_cog_ops(cog)` scans the instance's bound
  methods for specs and registers the batch **all-or-none**. A duplicate name or
  a malformed declaration registers *zero* ops and ejects the cog, so a loaded
  cog never has half its ops missing.
- **On unload** — `registry.unregister_owner(cog)` drops the batch, in a
  `finally`, so a cog whose own teardown raises still leaves no orphaned ops
  (an op whose owner is gone would fail confusingly at call time and keep its
  name reserved against the next registration). In practice unload happens at
  shutdown teardown: the cog set is fixed at boot (#86).

Ops are bound methods, so they see cog state (`self.bot`, caches, config
helpers) exactly as your commands do.

### Config keeps your op's name while its cog is disabled

The agent and settings panel query the registry **live**; MCP builds its tool
surface from the registry at server startup and keeps it until restart. Neither
uses an import-time snapshot that misses loaded cogs. Registration makes an op
eligible for exposure; frontend configuration selects exposure, and each call
is authorized by its frontend's configured access policy. MCP's unset allowlist exposes the non-SELF
registered universe; registering a cog must not write exposure settings.

When a cog is not loaded (disabled via `disabled_cogs`), its op names stay in
the stored `agent_ops_whitelist` / `mcp_tools_enabled` config lists (and the
per-guild `agent_ops_gate` entries survive the same way), simply filtered out
of the *effective* set. Re-enabling the cog restores the guild's choice instead
of silently losing it. Don't write code that prunes unknown names out of stored
config.

### Checklist

- [ ] Logic lives in a service method; command and op both call it
- [ ] Op impl is `async`, returns plain result data, and leaves UI replies to
      its frontend; declared send actions report what was sent
- [ ] Name is unique registry-wide and reads as a tool name
- [ ] Description written for a model, including what it does *not* do
- [ ] Descriptions explain behavior without fixed ACL claims; configure access in `/aisettings`
- [ ] `scope=OpScope.GUILD` only if it genuinely cannot act outside the guild
- [ ] `group` is a kebab-case id; new cog groups use `group_label=` on `@op`, not a line in `OP_GROUPS`
- [ ] The bot restarts cleanly twice in a row with the cog in the boot set
      (no duplicate-name error from the batch registering again)

Live examples: `cogs/setrole.py` (four ops sharing the slash commands'
services), `cogs/danbooru.py` (one op sharing the prefix command's
search service), `cogs/auto_response.py` (three ops sharing the admin
panel's services — the modal was carrying the validation until they were
factored out) and `cogs/media.py` (two ops: `list_media`, and
`post_media`, which ACTS rather than returning data, because the `!<name>`
surface it mirrors uses library names rather than host filesystem paths).

### Media tools and discovery

The media cog already supplies two behavioral primitives:

| Tool | Action | Access |
|------|--------|------------------|
| `list_media(guild_id?)` | Return sorted filenames; MCP must select a guild, chat defaults to the invoking guild | Configured in `/aisettings` |
| `post_media(channel_id, name)` | Send the matching library file to a visible guild channel | Configured in `/aisettings` |

`post_media` accepts a filename or prefix of at least two characters, like
`!<name>`. Prefer a full filename returned by `list_media` when discovering
an item. A successful result contains `status`, the matched `name`, and
`message_id`; the attachment has already been sent. Use `stay_quiet` when
the in-chat request needs only the clip and no final reply. Paths are never
returned. Addition and deletion are admin-panel actions (`/media`).

Media additions allow one download per guild and two across the bot. Direct
HTTP transfers use finite connect/read timeouts; streamed downloads and yt-dlp
staging enforce a source budget of twice the guild upload limit, with a 200 MiB
ceiling. Published files must fit the guild upload limit and a 100 MiB ceiling.
yt-dlp downloads one item with finite socket timeouts and retries; progress
checks enforce a two-minute deadline. This deadline is cooperative during
progress callbacks, not a hard process timeout across extraction and merging.
ffmpeg trimming has a 60-second process timeout. Failed downloads remove staging
files and release admission slots.

Activation uses the [global and guild gates](config-system.md#enabling-cog-tools).
The stable `@op` description, followed by its `agent_guidance`, becomes the
Pydantic tool description (`core/agent_loop.py`, `Tool.from_schema`), so it
reaches the model only when the tool is offered. The schemas of every tool
the invoker may call are sent with the run; `list_media` discovers library
data on demand.

## Registering event reports

Features that emit guild event reports use the headless shared
[event logging service](event-logging.md). Register stable categories in
`cog_load`, unregister the owner in `cog_unload`, and call `report` from the
producer. `/logsettings` discovers registrations; do not add feature listeners
or feature inventories to a central logging cog. Error and permission-denial
reporting continues through the independent mandatory error pipeline.

## Advanced Features

Event listeners (`@commands.Cog.listener()`) and background tasks
(`@tasks.loop`) are standard discord.py — see the
[discord.py docs](https://discordpy.readthedocs.io/en/stable/ext/tasks/).
Repo rules: an `on_message` listener must return early on
`message.author.bot`, and a background task started in `__init__` must be
cancelled in `cog_unload`.

Config works without a live Context — pass a guild id directly:
`self.bot.config.set(1234567890, "setting_name", True)`.

### Panel components

Use `InvokerOnlyView` from `core.panels` before the Discord view base in the
inheritance list. It provides invoker checks and timeout cleanup. It does not
replace `is_admin` / `is_superadmin`: recheck the relevant predicate on control
callbacks and modal submissions, including after the invoker has been demoted.

For a fixed `discord.ui.View`, `@discord.ui.button(...)` declares a button on an
async method with `(self, interaction, button)`; see `_ConfirmEditView` in
[setrole.py](../cogs/setrole.py). A callback decorator does not supply
permission checks.

For dynamic settings, follow [AiSettingsView](../cogs/gpt.py) or
[LogSettingsView](../cogs/error_handler.py): build a
`discord.ui.LayoutView` from `TextDisplay`, `ActionRow`, buttons, and selectors,
assign callbacks, and rebuild it from current config after an edit. Use a
`discord.ui.Modal` for typed input. `on_submit` and `interaction_check` are
methods, not decorators. Keep slash panels ephemeral and store the panel message
when needed for edits and timeout cleanup. Components V2 panels set
`expiry_text = None` because their message has no separate content field.

## Testing & Restarting Tips

Follow the [test policy](testing.md). A new cog or op does not need its own
schema, metadata, forwarding, and payload test bundle.

- **The cog set is fixed at boot (#86)** — there is no hot-reload. To pick up a
  code change, restart the bot: `!restart` in Discord (or the `!cogs` panel's
  Restart button — same exit path), or restart the service from the shell,
  which is also where deployment `git pull`s happen.
- Run `venv/bin/python -m pytest tests/` before restarting; a cog that fails to import is reported
  to Discord at startup but simply won't be there.
- Let unexpected failures reach the central error handler. Catch only when
  recovering or adding context; explicitly report handled failures through
  the [error pipeline](error-handling.md#logging-errors-manually).
- Keep commands async-friendly and avoid blocking calls

For a systemd deployment, restart the installed unit's process:

```bash
bot_pid=$(systemctl show "$UNIT".service -p MainPID --value)
if [[ "$bot_pid" =~ ^[1-9][0-9]*$ ]]; then
    kill -INT "$bot_pid"
else
    echo "No running bot process found for $UNIT.service" >&2
fi
```

`$UNIT` is the name chosen by `scripts/install_service.sh` (the directory name
by default). SIGINT lets the Python shutdown path flush buffered config;
plain `kill` sends SIGTERM and can skip that finalizer. Validate the PID:
`kill 0` would signal the caller's process group. systemd relaunches the bot
in about three seconds. Never use `pkill -f`
(it can match its own command), or `sudo systemctl restart` from a session that
cannot supply a password. `Restart=always` relaunches a killed process.

## Disabling Cogs Per Deployment
- `!cogs` (superadmin panel) or `!disable my_cog` / `!enable my_cog` maintain
  the global `disabled_cogs` config list. These write config only and bind at
  the next restart. A disabled cog stays on disk but is skipped by startup
  until re-enabled.
- This is how downstream forks of this codebase carry upstream cogs without
  running them — disable, don't delete, so upstream merges stay clean.
- Only IDs in `core.cog_discovery.PROTECTED_COGS` are exempt: `control` and
  `admin`. Operator controls show the protection reason; manually listing these
  IDs in `disabled_cogs` cannot remove the recovery path.
- After restart, a disabled feature has no commands, listeners, tasks, setup-time
  views or behavioral ops. Settings and shared services remain; assigned roles,
  reactions and posted messages are not undone. Independent raw API primitives
  retain their own exposure and permission policy.
- The switch is global and deployment-wide. Live guild settings, such as event
  report route enabled flags, control their behavior separately.

### Shared agent execution

`core.agent_loop.run_agent_turn` owns tool construction, terminal quiet,
usage logging, telemetry and the hard-limit fallback. GPT delegates to it;
other trusted callers supply their assembled messages, context, resolved tool
names, closing request, metadata and optional dispatch-validity hook. Persona,
history scraping, lifecycle checks and delivery remain with the caller.
Use `resolve_agent_tools(ctx, scopes)` before assembling history/guidance, and
include that same list in the cache key. It returns only the tools this invoker
may call, so the model is never offered a tool it would be refused.
Descriptions and per-tool guidance reach the model through the tool
definitions. `build_agentic_guidance(tool_names, guild_id, channel_id)` does
not list tool names; it adds the guild/channel IDs and the loop contract (a
response without a tool call ends the turn and is posted).

The action budget (`ai_tool_budget`, default 8) is enforced in
`core/agent_loop.py`, not by a pydantic-ai tool-call limit: calls past the
budget get an in-band refusal telling the model to answer now, and the last
three results carry `tool_calls_remaining`. The only hard stop is a
model-request limit of budget + 2; hitting it runs one tool-less fallback that
explains the results so far.

Set `sequential=True` on an op whose writes must execute sequentially in the
provider loop; this metadata is carried by both registration paths into Tool.
This does not replace storage transactions or cancellation checks. The
synchronous `validity_check` hook runs immediately before dispatch; services
with stronger atomic lifecycle requirements must enforce them at mutation.
`LLMClient.run_agent(max_retries=0)` optionally disables SDK transport retries.
Omitting the override preserves SDK defaults; it does not change Agent
validation retries. The shared runner forwards it to the main run and the fallback.

## Panel conventions

Use the same short noun for the slash command and hidden prefix fallback.
Open settings privately. Start with the current server and channel, label
each choice by its purpose and show the effective selection above the controls.
Selecting an item previews it. Use **Save** to apply changes, **Remove** for
a saved item and **List** to review existing settings. Disable actions that
cannot succeed. Recheck access on submission and explain how to correct a
rejected choice. Show the resulting state in the same panel.
