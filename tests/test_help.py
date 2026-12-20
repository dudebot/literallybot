from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands
import pytest

from cogs.help import build_help_pages
from core.permissions import is_superadmin


class MixedAccess(commands.Cog):
    tools = app_commands.Group(name="tools", description="Server tools", guild_only=True)

    @tools.command(name="show")
    async def show(self, interaction: discord.Interaction):
        pass

    @tools.command(name="edit")
    @app_commands.check(is_superadmin)
    async def edit(self, interaction: discord.Interaction):
        pass


@pytest.mark.asyncio
async def test_group_help(discord_environment):
    """Catches: expanding a visible group leaks its restricted commands to server admins."""
    bot, guild = discord_environment
    bot.help_command = None
    await bot.add_cog(MixedAccess())
    ctx = SimpleNamespace(bot=bot, guild=guild, author=guild.get_member(2), interaction=None)

    async def menu():
        pages = await build_help_pages(bot, ctx)
        return "\n".join(field.value for page in pages for field in page.fields)

    admin = await menu()
    assert "/tools show" in admin and "/tools edit" not in admin
    bot.config.set_global("superadmins", [ctx.author.id])
    assert "/tools edit" in await menu()
    ctx.guild = None
    assert "/tools" not in await menu()
