# Error Handling Guide

This guide covers how errors flow through LiterallyBot and how to handle them in your cogs.

## Error Flow Overview

```
Command/Event triggers error
        ↓
Global handler (bot.py)
  - on_command_error      → handle_command_error()
  - on_app_command_error  → handle_app_command_error()
  - on_error              → handle_event_error()
        ↓
core/error_handler.py
  - Suppresses recognized dynamic shortcuts (CommandNotFound only)
  - Classifies and logs to bot.logger
  - Rate-limits duplicate errors
  - Sends embed to Discord channels
        ↓
Discord error channels
  - Guild channel (if configured)
  - Global channel (independent; unknown commands opt-in)
```

All unhandled errors flow through this pipeline automatically. You don't need to do anything special for errors to be logged.

## Handling User Input Errors

When users provide bad input, **don't rely on discord.py's type converters** to catch it. Parse and validate input yourself so you can give friendly error messages.

### Bad: Relying on Converters

```python
@commands.command()
async def remindme(self, ctx, number: int, unit: str, *, text: str):
    # If user types "!remindme in 6 days", discord.py tries to convert
    # "in" to int, fails, and throws BadArgument to the global handler.
    # User gets no feedback, you get an error log.
    ...
```

### Good: Parse It Yourself

```python
@commands.command()
async def remindme(self, ctx, *, args: str = None):
    usage = "Usage: `!remindme <number> <unit> <message>`"

    if not args:
        await ctx.send(usage)
        return

    parts = args.split(maxsplit=2)
    if len(parts) < 3:
        await ctx.send(usage)
        return

    number_str, unit, text = parts

    try:
        number = int(number_str)
    except ValueError:
        await ctx.send(usage)
        return

    # Now proceed with valid input
    ...
```

This gives users immediate feedback without polluting your error logs.

## Don't Use Local Error Handlers

Avoid `@command.error` decorators:

```python
# Don't do this
@mycommand.error
async def mycommand_error(self, ctx, error):
    if isinstance(error, commands.BadArgument):
        await ctx.send("Bad input!")
    else:
        raise error  # This still goes to global handler
```

Problems with this pattern:
1. The global `on_command_error` fires regardless of whether local handler exists
2. You end up fighting discord.py's error dispatch order
3. Re-raising creates confusing control flow

Just validate input in the command body instead.

## Suppressing CommandNotFound

Dynamic shortcuts run alongside discord.py command dispatch. A successful
listener does not consume the message; the command dispatcher can still report
`CommandNotFound`. Recognize the same input in both places; do not track message
IDs or rely on listener execution order.

Register a hook in the cog's `__init__` and unregister it in `cog_unload`. A
hook takes `(ctx, error)` and returns `True` to suppress the report. Hooks run
only for prefix `CommandNotFound`; invocation failures, event exceptions,
permission denials and stale slash registrations are never suppressed. A hook
that raises is reported as an unexpected error and does not suppress anything.
The dice example from `cogs/rng.py`:

```python
import re
from discord.ext import commands
from core.error_handler import register_error_whitelist_hook, unregister_error_whitelist_hook

DICE_PATTERN = re.compile(r"(?P<rolls>\d+)?d(?P<sides>\d+)", re.IGNORECASE)


class RNG(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        register_error_whitelist_hook(self._is_dice_command)

    def cog_unload(self):
        unregister_error_whitelist_hook(self._is_dice_command)

    def _is_dice_command(self, ctx, error):
        prefix = ctx.prefix
        return (bool(prefix) and not ctx.message.author.bot
                and DICE_PATTERN.fullmatch(ctx.message.content[len(prefix):].strip()) is not None)
```

Match exactly what the listener handles, with the same prefix, case and
whitespace rules. `!999d67` is recognized (RNG replies "too many dice");
`!2d20 extra` is not, and stays an unknown command. `cogs/media.py` uses the
same hook for `!<filename>` shortcuts, checking the whole filename.

## Logging Errors Manually

For errors you catch yourself but still want logged to Discord:

```python
from core.error_handler import log_error_to_discord, ErrorCategory, ErrorSeverity
import asyncio

try:
    result = await some_api_call()
except Exception as e:
    self.logger.error(f"API call failed: {e}", exc_info=True)
    await ctx.send("Something went wrong.")

    # Also send to Discord error channels
    asyncio.create_task(log_error_to_discord(
        self.bot, e, 'my_command_api_call',
        category=ErrorCategory.COMMAND_ERROR,
        severity=ErrorSeverity.ERROR,
        extra_info=f"User: {ctx.author}",
        guild_id=ctx.guild.id if ctx.guild else None
    ))
```

## Severity and command activity

| Situation | Severity | Discord behavior |
|-----------|----------|------------------|
| Recognized dice/media shortcut | — | Suppressed before logging |
| Unknown prefix command | INFO | Local log always; Discord opt-in per destination |
| Permission or server-only refusal | WARNING | Always sent to configured destinations as **Command denied** |
| Cooldown or prefix input validation exception | WARNING | Command warning, without a traceback |
| Unexpected command/event exception, bot missing permissions, stale slash registration | ERROR | Always sent to configured destinations, with traceback |
| Explicit critical report | CRITICAL | Always sent to configured destinations, with traceback |

Unknown commands use category `command_not_found` and title **Command not found**.
Denials use `command_denied` and include the **required** and **user** access levels
in both the reply and log. Requirements come from `gate_of()` metadata on the
existing `is_admin` / `is_superadmin` check decorators (including parent groups).
The actual user tier is evaluated by those same helpers. Role/Discord-permission
checks name their requirement; an untagged custom check is labeled as such rather
than guessing an admin level. Bot permission failures are errors, not user denials.

Both command frontends unwrap invocation failures for useful tracebacks, without
mistaking an exception raised inside a command for a routine dispatcher refusal.
Input errors are logged by type, without the text. Unknown-command local logs
include the attempted name (servers only), user, guild, channel, and
source message link. The Discord toggle affects only Discord delivery.

## Log settings

Open **`/logsettings`** (ephemeral) or **`!logsettings`** for the prefix fallback.
The panel follows `/aisettings`: invoker-only, guild-only, bot-admin-gated, and
Manage Messages pinned in the slash picker. Every interaction and modal submission
rechecks current permissions.

- **Server errors** edit this server's destination and routes; optionally enable
  **Command not found** reports (default off).
- **Server events** guild admins configure [registered event reports](event-logging.md),
  including membership/activity and honeypot. These controls are independent of
  error routing and cannot suppress exceptions or permission denials.
- **All bot errors** superadmins only. Edit the destination for all servers and DMs,
  its independent unknown-command toggle, and the 1–60 minute duplicate-alert
  interval modal (default 5). The panel cannot remove the global destination.
- Select a route, then a text channel. **Reset route** removes an override.
  **Remove server destination** disables local delivery but leaves global
  reporting alone. The bot needs View Channel, Send Messages, and Embed Links.

Exceptions and denials have no off toggle. A destination must still be configured
and reachable. Selecting a channel in **All bot errors** selects from the server where the
panel was opened; an existing destination in another server is retained until
explicitly changed. Stored settings are read on each report and take effect
immediately; new code and cog declarations require a restart.

Guild and global routing are **independent**, not fallback/override scopes.
An event can go to both; the same destination receives only one copy. Within each
scope: specific category → legacy `command_error` route for command activity →
severity → default channel. The panel labels the legacy route **Commands (fallback)**.
A default channel is required before any routes activate. Existing route maps are
preserved when another setting changes. See `error_logging` in
[config-system.md](config-system.md).

## Duplicate alerts

A user whose `!` command fails always gets an answer: a denial, a cooldown, the
command's usage, or a plain failure sentence. Unknown commands stay silent.

The global interval applies per destination, source guild, category, command/event,
exception type, and message. Unknown commands and denials also distinguish users,
so one user's activity cannot hide another's. Local logs are not rate-limited.
The next alert after the interval says how often the error repeated meanwhile.
Failed sends are logged locally and do not consume the next retry's cooldown.
