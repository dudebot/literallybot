from discord.ext import commands
import discord
from dotenv import load_dotenv
import os
import sys
from core.config import Config
from core import bootstrap
from core.dm_log import log_dm, row_from_message
from core.ops import registry as ops_registry
from core.event_logging import registry as event_registry
from core.error_handler import (
    handle_command_error, handle_app_command_error, handle_event_error,
    handle_cog_load_failures
)
import logging
from logging.handlers import RotatingFileHandler
os.makedirs('logs', exist_ok=True)
logging.basicConfig(level=logging.INFO,
    format='%(asctime)s %(levelname)s:%(name)s: %(message)s',
    handlers=[
        RotatingFileHandler('logs/bot.log', maxBytes=5*1024*1024, backupCount=5),
        logging.StreamHandler()
    ])
logger = logging.getLogger(__name__)

class LiterallyBot(commands.Bot):
    async def setup_hook(self):
        pending = getattr(self, "_pending_token", None)
        if pending:
            self._pending_token = None
            try:
                bootstrap.persist_token(self.config, pending)
            except Exception:
                logger.error("Login succeeded but saving the token failed; "
                             "the bot is running, you will be prompted again "
                             "next start.", exc_info=True)
        await load_cogs()

    async def add_cog(self, cog, **kwargs):
        try:
            await super().add_cog(cog, **kwargs)
        except BaseException:
            if self.get_cog(cog.qualified_name) is not cog:
                event_registry.unregister(cog)
            raise
        try:
            names = ops_registry.register_cog_ops(cog)
        except Exception:
            try:
                await super().remove_cog(cog.qualified_name)
            finally:
                event_registry.unregister(cog)
            raise
        if names:
            logger.info(f"Registered {len(names)} op(s) from {cog.qualified_name}: "
                        f"{', '.join(names)}")

    async def remove_cog(self, name, **kwargs):
        cog = self.get_cog(name)
        try:
            return await super().remove_cog(name, **kwargs)
        finally:
            if cog is not None:
                event_registry.unregister(cog)
                removed = ops_registry.unregister_owner(cog)
                if removed:
                    logger.info(f"Unregistered {len(removed)} op(s) from {name}: "
                                f"{', '.join(removed)}")


bot = LiterallyBot(command_prefix='!', intents=discord.Intents.all(),
                   allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
bot.logger = logger
bot.config = Config()

async def load_cogs():
    from core.cog_discovery import list_cog_modules

    failed_cogs = []
    for cog_name in list_cog_modules(bot.config):
        try:
            await bot.load_extension(cog_name)
            logger.info(f"Successfully loaded {cog_name}")
        except Exception as exc:
            logger.error(f"Failed to load {cog_name}: {exc}", exc_info=True)
            failed_cogs.append({
                'name': cog_name, 'error': str(exc), 'type': type(exc).__name__,
            })
    bot.failed_cogs = failed_cogs

@bot.event
async def on_ready():
    logger.info(f'{bot.user.name} is online and ready!')

    if not getattr(bot, "_superadmin_bootstrapped", False):
        bot._superadmin_bootstrapped = True
        try:
            await bootstrap.bootstrap_superadmin(bot)
        except Exception:
            logger.error("Superadmin bootstrap failed; use !claimsuper.",
                         exc_info=True)

    if not getattr(bot, "_synced", False):
        try:
            await bot.tree.sync()
            bot._synced = True
        except Exception:
            logger.error("Slash command sync failed; run !sync to retry.",
                         exc_info=True)

    if getattr(bot, '_mcp_ops_task', None) is None:
        try:
            from core.mcp_server import maybe_start_in_bot
            bot._mcp_ops_task = maybe_start_in_bot(bot)
        except Exception as e:
            logger.error(f"Failed to start MCP ops server: {e}", exc_info=True)

    await handle_cog_load_failures(bot, getattr(bot, "failed_cogs", None))

@bot.event
async def on_message(message):
    if message.author.bot:
        allowlist = bot.config.get(None, "command_author_allowlist", scope="global") or []
        if message.author.id in allowlist:
            prefixes = await bot.get_prefix(message)
            if isinstance(prefixes, str):
                prefixes = [prefixes]
            if any(message.content.startswith(p) for p in prefixes):
                ctx = await bot.get_context(message)
                if not ctx.valid and message.author.id == bot.user.id:
                    prefix = next((p for p in prefixes if message.content.startswith(p)), None)
                    if prefix is not None and ctx.view.skip_string(prefix):
                        ctx.invoked_with = ctx.view.get_word()
                        ctx.prefix = prefix
                        ctx.command = bot.all_commands.get(ctx.invoked_with)
                if ctx.valid:
                    logger.info(
                        f'Processing allowlisted bot-authored command from '
                        f'{message.author} (ID: {message.author.id}): {message.content[:100]}'
                    )
                    await bot.invoke(ctx)
        return
    if isinstance(message.channel, discord.DMChannel):
        logger.info(f'Received DM from {message.author} (ID: {message.author.id}): {message.content}')
        try:
            log_dm(message.author.id, row_from_message(message, message.author.id))
        except Exception as dm_log_error:
            logger.error(f"Failed to persist inbound DM: {dm_log_error}")
    await bot.process_commands(message)

@bot.event
async def on_command_error(ctx, error):
    await handle_command_error(bot, ctx, error)

@bot.event
async def on_command(ctx):
    logger.info(f'Command {ctx.command} invoked by {ctx.author} (ID: {ctx.author.id}) args={ctx.args} kwargs={ctx.kwargs}')

@bot.event
async def on_command_completion(ctx):
    logger.info(f'Command {ctx.command} completed by {ctx.author} in {ctx.channel}')

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: Exception):
    await handle_app_command_error(bot, interaction, error)

@bot.event
async def on_error(event, *args, **kwargs):
    await handle_event_error(bot, event, *args, **kwargs)

if __name__ == "__main__":
    load_dotenv()

    try:
        bootstrap.run_bot(bot)
    except SystemExit:
        raise
    except Exception:
        logger.critical('Bot terminated unexpectedly', exc_info=True)
        sys.exit(1)
    finally:
        bot.config.shutdown()
        logger.info('Config system shutdown complete')
