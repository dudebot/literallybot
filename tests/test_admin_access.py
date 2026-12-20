from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from cogs.admin import Admin


@pytest.mark.asyncio
async def test_owner_recovery(discord_environment, monkeypatch):
    """Catches: a first caller claiming superadmin in place of the application owner."""
    bot, guild = discord_environment
    info = SimpleNamespace(team=None, owner=SimpleNamespace(id=2))
    monkeypatch.setattr(bot, "application_info", AsyncMock(return_value=info))
    ctx = SimpleNamespace(author=guild.get_member(1), guild=None, send=AsyncMock())
    admin = Admin(bot)
    await admin.claimsuper.callback(admin, ctx)
    assert bot.config.get_global("superadmins") == [2]


@pytest.mark.asyncio
async def test_claim_audit(discord_environment, monkeypatch):
    """Catches: a successful persistent admin claim leaving no trace in the server log."""
    bot, guild = discord_environment
    delivered = []

    async def send(channel, content, **kwargs):
        delivered.append((channel.name, content))

    monkeypatch.setattr(discord.TextChannel, "send", send)
    ctx = SimpleNamespace(author=guild.get_member(2), guild=guild, channel=guild.get_channel(11),
                          invoked_with="claimadmin", send=AsyncMock())
    admin = Admin(bot)
    await admin.cog_load()
    try:
        await admin.claimadmin.callback(admin, ctx)
        assert bot.config.get(ctx, "admins") == [2]
        assert any(name == "log" and "!claimadmin" in text and "<@2>" in text
                   for name, text in delivered)
    finally:
        admin.cog_unload()
