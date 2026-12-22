import asyncio
import io
import time

import aiohttp
import discord
from discord.ext import commands

from core.messages import safe_delete
from core.panels import InvokerOnlyView
from core.permissions import is_superadmin

MAX_LISTED = 5000
_REQUEST_ERRORS = (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError)


class _DeleteListedView(InvokerOnlyView, discord.ui.View):
    expiry_text = "Nothing was deleted: the confirmation expired. Run the command again."

    def __init__(self, cog, ctx, listed):
        super().__init__(timeout=600)
        self.cog = cog
        self.ctx = ctx
        self.invoker_id = ctx.author.id
        self.listed = listed
        delete = discord.ui.Button(label=f"Delete these {len(listed)} messages",
                                   style=discord.ButtonStyle.danger)
        delete.callback = self.delete
        self.add_item(delete)
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        cancel.callback = self.cancel
        self.add_item(cancel)

    async def delete(self, interaction: discord.Interaction):
        listed, self.listed = self.listed, []
        self.stop()
        if not listed:
            await interaction.response.defer()
            return
        if not is_superadmin(interaction):
            await interaction.response.edit_message(
                content="Nothing was deleted: you are no longer a superadmin.", view=None)
            return
        await interaction.response.edit_message(
            content=f"Deleting {len(listed)} listed messages...", view=None)
        await self.cog._delete_listed(self.ctx, listed)

    async def cancel(self, interaction: discord.Interaction):
        self.listed = []
        self.stop()
        await interaction.response.edit_message(content="Cancelled. Nothing was deleted.", view=None)


class Cleanup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.logger = bot.logger

    @commands.group(name='cleanup', hidden=True, invoke_without_command=True)
    @commands.check(is_superadmin)
    async def cleanup(self, ctx):
        """Bulk message cleanup utilities."""
        await ctx.send(
            "**Cleanup commands:**\n"
            "`!cleanup user <user_id>` - Messages by a user\n"
            "`!cleanup gone` - Messages by users who left the server\n"
            "`!cleanup replies <user_id>` - Replies to a user\n"
            "`!cleanup stale-replies` - Replies to any user who left the server\n"
            "`!cleanup full <user_id>` - Messages by and replies to a user, and stale replies\n"
            "\nEach one lists what it found and deletes only after you press the button. "
            "Add `--dry` for the list without a button.",
            delete_after=30
        )

    @cleanup.command(name='user')
    @commands.check(is_superadmin)
    async def cleanup_user(self, ctx, user_id: int, *, options: str = ""):
        """List messages by a specific user ID, then offer to delete them."""
        await self._run_cleanup(ctx, options, author_id=user_id)

    @cleanup.command(name='gone')
    @commands.check(is_superadmin)
    async def cleanup_gone(self, ctx, *, options: str = ""):
        """List messages by users who have left the server, then offer to delete them."""
        await self._run_cleanup(ctx, options, gone_authors=True)

    @cleanup.command(name='replies')
    @commands.check(is_superadmin)
    async def cleanup_replies(self, ctx, user_id: int, *, options: str = ""):
        """List replies to a specific user ID, then offer to delete them."""
        await self._run_cleanup(ctx, options, reply_to_id=user_id)

    @cleanup.command(name='stale-replies')
    @commands.check(is_superadmin)
    async def cleanup_stale_replies(self, ctx, *, options: str = ""):
        """List replies to any user who has left the server, then offer to delete them."""
        await self._run_cleanup(ctx, options, reply_to_gone=True)

    @cleanup.command(name='full')
    @commands.check(is_superadmin)
    async def cleanup_full(self, ctx, user_id: int, *, options: str = ""):
        """List messages by a user, replies to them and replies to departed users, then offer to delete them."""
        await self._run_cleanup(ctx, options, author_id=user_id, reply_to_id=user_id, reply_to_gone=True)

    async def _has_left(self, message, known):
        author = message.author
        if author.bot or message.webhook_id or message.guild.get_member(author.id):
            return False
        if author.id not in known:
            try:
                await message.guild.fetch_member(author.id)
                known[author.id] = False
            except discord.NotFound:
                known[author.id] = True
        return known[author.id]

    async def _match(self, message, known, author_id, gone_authors, reply_to_id, reply_to_gone):
        if message.author.id == author_id:
            return "by the user", None
        if gone_authors and await self._has_left(message, known):
            return "by a departed user", message.author.id
        original = message.reference and message.reference.resolved
        if isinstance(original, discord.Message):
            if original.author.id == reply_to_id:
                return "reply to the user", None
            if reply_to_gone and await self._has_left(original, known):
                return "reply to a departed user", original.author.id
        return None

    async def _run_cleanup(self, ctx, options, *, author_id=None, gone_authors=False,
                           reply_to_id=None, reply_to_gone=False):
        if ctx.guild is None:
            await ctx.send("This command must be used in a server.")
            return
        if options.split() not in ([], ["--dry"]):
            await ctx.send("Nothing was scanned: the only option is `--dry`.")
            return

        if not ctx.channel.permissions_for(ctx.guild.me).attach_files:
            await ctx.send("Nothing was scanned: I need Attach Files here to show you the list.")
            return

        await safe_delete(ctx, self.logger)
        status = await ctx.send("Scanning all text channels. Nothing is deleted yet.")
        listed, lines, skipped, known = [], [], [], {}
        last_update = time.monotonic()
        channels = ctx.guild.text_channels
        for i, channel in enumerate(channels, 1):
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.read_message_history and perms.manage_messages):
                skipped.append(f"#{channel.name}: missing Read Message History or Manage Messages")
                continue
            if time.monotonic() - last_update >= 4.0:
                last_update = time.monotonic()
                try:
                    await status.edit(content=f"Scanning channel {i}/{len(channels)}: "
                                              f"{len(listed)} found. Nothing is deleted yet.")
                except _REQUEST_ERRORS:
                    pass
            try:
                async for message in channel.history(limit=None, oldest_first=True):
                    if message.id == status.id:
                        continue
                    match = await self._match(message, known, author_id, gone_authors,
                                              reply_to_id, reply_to_gone)
                    if match:
                        reason, gone_id = match
                        listed.append((message, gone_id))
                        lines.append(f"{message.created_at:%Y-%m-%d %H:%M} #{channel.name} "
                                     f"author {message.author.id} {reason} {message.jump_url}")
                        if len(listed) == MAX_LISTED:
                            break
            except _REQUEST_ERRORS as exc:
                skipped.append(f"#{channel.name}: scan stopped early ({type(exc).__name__})")
            if len(listed) == MAX_LISTED:
                break

        self.logger.info("Cleanup scan by %s in guild %s: %s listed, %s channels skipped",
                         ctx.author.id, ctx.guild.id, len(listed), len(skipped))
        text = f"Found {len(listed)} messages. Nothing has been deleted."
        if len(listed) == MAX_LISTED:
            text += f" The scan stopped at {MAX_LISTED}; run it again afterwards for the rest."
        if skipped:
            text += f" {len(skipped)} channels were not fully scanned."
        extra = {}
        if lines or skipped:
            report = "\n".join(lines + ["", "Not fully scanned:"] * bool(skipped) + skipped)
            extra["file"] = discord.File(io.BytesIO(report.encode()), "cleanup.txt")
            text += " The full list is attached."
        if listed and not options:
            extra["view"] = _DeleteListedView(self, ctx, listed)
        message = await ctx.send(text, **extra)
        if "view" in extra:
            extra["view"].message = message
        await status.delete(delay=0)

    async def _delete_listed(self, ctx, listed):
        deleted = missing = kept = failed = 0
        for message, gone_id in listed:
            if gone_id and ctx.guild.get_member(gone_id):
                kept += 1
                continue
            try:
                await message.delete()
                deleted += 1
            except discord.NotFound:
                missing += 1
            except _REQUEST_ERRORS as exc:
                failed += 1
                self.logger.warning("Cleanup could not delete message %s: %r", message.id, exc)
        self.logger.info("Cleanup by %s in guild %s: deleted=%s missing=%s kept=%s failed=%s",
                         ctx.author.id, ctx.guild.id, deleted, missing, kept, failed)
        text = f"Cleanup finished: {deleted} deleted."
        if missing:
            text += f" {missing} were already gone."
        if kept:
            text += f" {kept} were kept because the person came back."
        if failed:
            text += f" {failed} could not be deleted; see the log."
        await ctx.send(text)


async def setup(bot):
    await bot.add_cog(Cleanup(bot))
