from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from cogs.chatmirror import ChatMirror


@pytest.mark.asyncio
async def test_routes(discord_environment, monkeypatch):
    """Catches: accepting repeated routes or relaying bot replies causes duplicate posts."""
    bot, guild = discord_environment
    cog = ChatMirror(bot)
    send = AsyncMock()
    monkeypatch.setattr(discord.TextChannel, "send", send)
    cog.add(10, 13, 1)
    cog.add(11, 13, 1)
    with pytest.raises(ValueError):
        cog.add(10, 13, 1)
    with pytest.raises(ValueError):
        cog.add(10, 10, 1)
    message = SimpleNamespace(guild=guild, author=SimpleNamespace(bot=False, display_name="Bob"),
                              webhook_id=None, is_system=lambda: False, jump_url="url",
                              content="hello", attachments=[], stickers=[])
    for channel in (10, 11):
        message.channel = guild.get_channel(channel)
        await cog.on_message(message)
    message.author.bot = True
    await cog.on_message(message)
    assert send.await_count == 2


def test_access(discord_environment):
    """Catches: a member who cannot send to the destination can set up a relay."""
    bot, guild = discord_environment
    guild.default_role._permissions &= ~discord.Permissions(send_messages=True).value
    with pytest.raises(ValueError):
        ChatMirror(bot).add(10, 13, 1)
