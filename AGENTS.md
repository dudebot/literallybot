# Agent notes

LiterallyBot is a modular Discord bot using Python 3.11+ and discord.py.
Keep shared features deployment-neutral and one-time server changes out of code.

Read the guide for the subsystem you’re changing. Follow an existing pattern
and verify the result from the user’s point of view.

## Where to look

- **Writing a cog, commands, panels, ops:** [cog development](docs/cog-development.md)
  (has a full template) and [decorators](docs/decorators.md). Live examples:
  [RNG](cogs/rng.py) for a small cog, [log settings](cogs/error_handler.py)
  for an admin panel, [reaction roles](cogs/setrole.py) for a command and an
  op sharing one implementation.
- **Config:** [API and key registry](docs/config-system.md). Document new keys there.
- **Who may do what, the AI agent path, MCP:** [architecture](docs/architecture.md)
  and [security](docs/security.md).
- **Logging:** [error handling](docs/error-handling.md).
- **What must keep working:** [the spec](docs/spec.md) and [testing](docs/testing.md).
- **Why something is the way it is:** [decision records](docs/decision-records.md).
  The newest entry wins; older ones may be marked superseded.

## Access levels

"Admin" always means the bot's own notion, from `core.permissions`:

- **Superadmin** (`is_superadmin`): the bot's operator, listed in `superadmins`
  in `configs/global.json`.
- **Bot admin** (`is_admin`): in the server's `admins` list (`!claimadmin`,
  `!addadmin`), or a Discord Administrator, or the server owner, or a superadmin.
- **Everyone**: no check.

**Commands** declare their level with one decorator:
`@commands.check(is_admin)` on a prefix command, `@app_commands.check(is_admin)`
on a slash command (same for `is_superadmin`). An admin panel is a hidden
`!name` plus a `guild_only` `/name` with `@panel_slash_pin()`, which only hides
it from members without Manage Messages. Copy [log settings](cogs/error_handler.py).

**Tool access** depends on the caller. For server chat, a superadmin selects
tools under `/aisettings` → **In-chat ops**. Bot admins then choose **Off**,
**Admin** or **Everyone** under **Server config**. Off includes superadmins.
MCP uses its own bearer credential and **MCP ops** list. When enabled with no
list, it exposes all eligible registered tools. Review that exposure when
adding a tool.

- Never write who may use a tool, or what it will refuse, into an op's
  description or guidance. The model is given only tools the user may call;
  if Discord refuses, it gets Discord's error.
- Never write `agent_ops_whitelist`, `agent_ops_gate` or `mcp_tools_enabled`
  from code. Registration must leave operator choices intact.
- `confirm_everyone=True` marks an op that can grant access or do lasting
  damage. It only makes the settings panel ask before opening it to Everyone.

## Panel behavior

- Start with the current server and channel when relevant. Show the selected
  scope and destination before applying changes. Keep private values out of
  public replies, including prefix fallbacks.
- Keep controls invoker-only. Recheck the current permission before applying
  an edit, including on modal submit. Use [panel conventions](docs/cog-development.md#panel-conventions)
  and page lists that can exceed Discord’s 25-option limit.

## Working rules

- Features live in `cogs/`, one file per purpose, and own their commands,
  listeners, tasks, views and `@op` methods. Shared logic and state live in
  `core/`. A cog never imports another cog; `core/` never imports a cog.
- If the AI or an MCP client should be able to do something a command does,
  add an `@op` method on the same cog that calls the same function.
- No hot reload: cogs load at boot. To stop one in a deployment, `!disable`
  it (stored in `disabled_cogs`) and restart. Don't rename a cog file: its
  name is the stored ID. Only `control` and `admin` cannot be disabled.
- Use `self.bot.config` for settings, `self.bot.logger` for logging,
  `core.messages.recursive_split` to split long messages, `core.panels` for
  panel views.
- No blocking calls in async handlers (`asyncio.to_thread` for file, network
  and subprocess work). No runtime data or credentials in git.

## Changing code

Run `venv/bin/python -m pytest` before restarting. The tests run the whole bot
against a stand-in Discord and AI provider and check what a person sees; they
prove [the spec](docs/spec.md). Never replace anything inside the bot in a test.
A bug fix starts with a test that fails. A deliberate change of behaviour
updates the spec line and its test together. After changing logic, run
`scripts/mutation_test.py` and look at what it says no test noticed. Details:
[testing](docs/testing.md).

This repo has no code comments; do not add any. A docstring stays only where the
program shows it to someone: command help, the feature list and script usage.

Code changes need a restart; follow the
[restart guide](docs/cog-development.md#restarting-tips). Startup publishes
global slash commands. `!sync clean` removes old guild copies in the current
server.
