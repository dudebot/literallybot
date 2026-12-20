"""Build both help menus from the commands registered by loaded cogs."""
import inspect
import re

import discord
from discord import app_commands
from discord.ext import commands

from core.permissions import GATE_SUPERADMIN, gate_of, get_superadmins, is_admin, is_superadmin


async def _slash_commands(command, ctx):
    """Check every level before exposing a group's subcommands."""
    if command.guild_only and ctx.guild is None:
        return
    checks = getattr(command, "checks", ()) or getattr(command, "__discord_app_commands_checks__", ())
    if not checks and command.default_permissions is not None and not is_admin(ctx):
        return
    for check in checks:
        if ctx.interaction is None:
            # A prefix invocation can't run Interaction predicates. Consult
            # the same access metadata as the command decorators.
            allowed = is_superadmin(ctx) if gate_of(check) == GATE_SUPERADMIN else is_admin(ctx)
        else:
            try:
                allowed = check(ctx.interaction)
                if inspect.isawaitable(allowed):
                    allowed = await allowed
            except app_commands.AppCommandError:
                return
        if not allowed:
            return
    if isinstance(command, app_commands.Group):
        for child in command.commands:
            async for leaf in _slash_commands(child, ctx):
                yield leaf
    else:
        yield command


async def _entries(ctx, prefix, slash):
    """Collapse equivalent spellings into one line, preferring the slash description."""
    entries = {}
    for command in prefix:
        if command.name == "claimsuper" and get_superadmins(ctx.bot.config):
            continue
        if command.hidden and not is_admin(ctx):
            continue
        try:
            if not await command.can_run(ctx):
                continue
        except commands.CommandError:
            continue
        # short_doc stops at the first physical line, often mid-sentence.
        paragraph = (command.help or "").split("\n\n", 1)[0]
        summary = re.split(r"(?<=\.)\s+", " ".join(paragraph.split()), maxsplit=1)[0]
        names = [command.name, *sorted(command.aliases, key=len)[:3]]
        token = " · ".join(f"`!{alias}`" for alias in names)
        entries[command.name] = (token, summary)
    for command in slash:
        async for leaf in _slash_commands(command, ctx):
            name = leaf.qualified_name
            token = f"`/{name}`"
            if name in entries:
                token += " · " + entries[name][0]
            entries[name] = (token, leaf.description)
    for name in sorted(entries):
        token, description = entries[name]
        yield f"{token} — {description}" if description else token


async def build_help_pages(bot, ctx):
    """Keep whole commands together within Discord's field and embed limits."""
    sections = [(name, cog.get_commands(), cog.get_app_commands())
                for name, cog in sorted(bot.cogs.items())]
    sections.append(("Other", [c for c in bot.commands if c.cog is None], []))
    pages = []
    for name, prefix, slash in sections:
        lines = []
        if name == "Media" and ctx.guild:
            lines.append("Post a server clip with `!<name>`. A short prefix works too.")
        async for line in _entries(ctx, prefix, slash):
            lines.append(line)
        if not lines:
            continue
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
        field = ""
        for line in lines:
            if len(line) > 1024:
                line = line[:1023] + "…"
            if len(field) + len(line) + 1 > 1024:
                _add_field(pages, label, field)
                field = ""
            field = f"{field}\n{line}" if field else line
        _add_field(pages, label, field)
    return pages


def _add_field(pages, name, value):
    if not pages or len(pages[-1].fields) == 25 or len(pages[-1]) + len(name) + len(value) > 6000:
        pages.append(discord.Embed(
            title="Available commands" if not pages else "More commands",
            description="Where both are listed, use either the slash command or its `!` shortcut.",
            colour=discord.Colour.blurple(),
        ))
    pages[-1].add_field(name=name, value=value, inline=False)


class Help(commands.Cog):
    """Command help grouped by feature."""

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self._original_help_command = self.bot.help_command
        self.bot.help_command = None

    async def cog_unload(self):
        self.bot.help_command = self._original_help_command

    @app_commands.command(name="help", description="Show commands available to you here")
    async def slash_help(self, interaction: discord.Interaction):
        ctx = await commands.Context.from_interaction(interaction)
        for embed in await build_help_pages(self.bot, ctx):
            await ctx.send(embed=embed, ephemeral=True)

    @commands.command(name="help")
    async def help_prefix(self, ctx):
        """Show commands available to you here."""
        for embed in await build_help_pages(self.bot, ctx):
            await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Help(bot))
