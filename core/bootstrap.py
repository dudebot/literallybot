import getpass
import logging
import os
import sys

logger = logging.getLogger(__name__)

TOKEN_ENV_VAR = "DISCORD_TOKEN"
TOKEN_CONFIG_KEY = "discord_token"
MAX_PROMPT_ATTEMPTS = 3

SOURCE_ENV = "env"
SOURCE_CONFIG = "config"
SOURCE_PROMPT = "prompt"

PORTAL_INSTRUCTIONS = """
No Discord bot token found.

Get one in about a minute:
  1. Open https://discord.com/developers/applications and click New Application
  2. Open the Bot tab, then Reset Token, then Copy
  3. On the same Bot tab, enable the Presence, Server Members and Message
     Content privileged intents, then Save Changes
  4. Paste the token below (it will not be echoed)

The token is saved to configs/global.json (mode 0600) once it logs in
successfully, so you only do this once.
""".strip()

PRIVILEGED_INTENTS_INSTRUCTIONS = """
Discord refused the connection: this bot needs privileged gateway intents
that are not enabled for the application.

  1. Open https://discord.com/developers/applications and pick the bot
  2. Bot tab -> Privileged Gateway Intents: enable Presence Intent,
     Server Members Intent and Message Content Intent
  3. Save Changes and start the bot again
""".strip()

NO_TTY_INSTRUCTIONS = """
No Discord bot token found, and stdin is not a terminal — so there is nobody
to prompt. Supply the token one of these ways and start again:

  Linux / macOS shell:  DISCORD_TOKEN=your_token ./start.sh
  Windows (cmd):        set DISCORD_TOKEN=your_token && start.bat
  Windows (PowerShell): $env:DISCORD_TOKEN='your_token'; .\\start.bat
  Game/hosting panel:   add a DISCORD_TOKEN startup variable in the panel
                        (Pterodactyl/Pelican: Startup tab; most panels have
                        an equivalent environment-variable field)
  Docker:               docker run -e DISCORD_TOKEN=your_token ...
  systemd:              Environment="DISCORD_TOKEN=your_token" in the unit,
                        or an EnvironmentFile= pointing at a 0600 file

Or run the bot once from an interactive terminal and paste the token at the
prompt — it is then stored in configs/global.json and no env var is needed.

Get a token at https://discord.com/developers/applications (New Application
-> Bot -> Reset Token), and on that Bot tab enable the Presence, Server
Members and Message Content privileged intents.
""".strip()


def resolve_token(config, *, stdin_is_tty=None, prompt=None, env=None):
    env = os.environ if env is None else env

    token = (env.get(TOKEN_ENV_VAR) or "").strip()
    if token:
        logger.info("Discord token: using the %s environment variable "
                    "(not persisted).", TOKEN_ENV_VAR)
        return token, SOURCE_ENV

    stored = config.get_global(TOKEN_CONFIG_KEY)
    if isinstance(stored, str) and stored.strip():
        logger.info("Discord token: using the stored `%s` global config value.",
                    TOKEN_CONFIG_KEY)
        return stored.strip(), SOURCE_CONFIG

    if stdin_is_tty is None:
        stdin_is_tty = _stdin_is_a_tty()

    if not stdin_is_tty:
        print(NO_TTY_INSTRUCTIONS, file=sys.stderr)
        raise SystemExit(1)

    prompt = getpass.getpass if prompt is None else prompt
    print(PORTAL_INSTRUCTIONS)
    for attempt in range(1, MAX_PROMPT_ATTEMPTS + 1):
        entered = (prompt("Bot token: ") or "").strip()
        if entered:
            return entered, SOURCE_PROMPT
        remaining = MAX_PROMPT_ATTEMPTS - attempt
        if remaining:
            print(f"Empty token — try again ({remaining} attempt(s) left).",
                  file=sys.stderr)
    print("No token entered. Nothing was saved.", file=sys.stderr)
    raise SystemExit(1)


def _stdin_is_a_tty():
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def persist_token(config, token):
    config.set_global(TOKEN_CONFIG_KEY, token)
    config.flush()
    logger.info("Discord token verified and saved to global config under `%s`. "
                "Future starts need no token entry.", TOKEN_CONFIG_KEY)


def run_bot(bot, run=None, **resolve_kwargs):
    import discord

    if run is None:
        def run(token):
            bot.run(token, log_handler=None)

    token, source = resolve_token(bot.config, **resolve_kwargs)
    bot._pending_token = token if source == SOURCE_PROMPT else None
    try:
        run(token)
    except discord.PrivilegedIntentsRequired:
        print(PRIVILEGED_INTENTS_INSTRUCTIONS, file=sys.stderr)
        raise SystemExit(1)
    except discord.LoginFailure:
        bot._pending_token = None
        if source == SOURCE_PROMPT:
            print("\nDiscord rejected that token — nothing was saved. Check "
                  "for a truncated copy/paste and run again.", file=sys.stderr)
        else:
            where = (f"the {TOKEN_ENV_VAR} environment variable"
                     if source == SOURCE_ENV
                     else f"the stored `{TOKEN_CONFIG_KEY}` global config value")
            print(f"\nDiscord rejected the token from {where}.\n"
                  f"It is wrong, revoked, or truncated — reset it in the "
                  f"Developer Portal and set it again.", file=sys.stderr)
        raise SystemExit(1)


async def bootstrap_superadmin(bot):
    from core.permissions import get_superadmins

    if get_superadmins(bot.config):
        return None

    try:
        info = await bot.application_info()
    except Exception as e:
        logger.error("Could not fetch application info for superadmin "
                     "bootstrap: %s. Run !claimsuper instead.", e)
        return None

    owner_id = _application_owner_id(info)
    if owner_id is None:
        logger.error("Application info carried no usable owner id; skipping "
                     "superadmin bootstrap. Run !claimsuper instead.")
        return None

    if get_superadmins(bot.config):
        logger.info("Superadmins were claimed while application info was in "
                    "flight; leaving the existing list alone.")
        return None

    bot.config.set_global("superadmins", [owner_id])
    bot.config.flush()
    logger.info("First run: granted superadmin to the application owner "
                "(ID: %s). Use !addsuperadmin to add more.", owner_id)
    return owner_id


def _application_owner_id(info):
    team = getattr(info, "team", None)
    if team is not None:
        for attr in ("owner_id", "owner_user_id"):
            team_owner = getattr(team, attr, None)
            if team_owner:
                return int(team_owner)
        owner_id = getattr(getattr(team, "owner", None), "id", None)
        return int(owner_id) if owner_id else None

    owner_id = getattr(getattr(info, "owner", None), "id", None)
    return int(owner_id) if owner_id else None
