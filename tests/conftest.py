import asyncio
import importlib
import json
import logging
import sys
import time
from pathlib import Path

import discord
import discord.http
import pytest
import pytest_asyncio

from fake_services import APP_ID, BOT_ID, OWNER_ID, FakeServices, user_payload

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SERVER, OTHER_SERVER = 42, 43
GENERAL, OTHER, LOG, NSFW, ELSEWHERE = 420, 421, 422, 423, 430
OWNER, MEMBER, SECOND, ADMIN = (OWNER_ID + offset for offset in range(4))
MEMBER_ROLE, ADMIN_ROLE, BOT_ROLE = 50, 52, 53
PERMISSIONS = 1024 | 2048 | 65536 | 64


class Problems(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.found = []

    def emit(self, record):
        self.found.append(self.format(record))


class World:
    def __init__(self, services, bot, module):
        self.services, self.bot, self.module = services, bot, module
        self.config = bot.config
        self.problems = Problems()
        self.clock_offset = 0

    async def start(self):
        logging.getLogger().addHandler(self.problems)
        self.bot._connection.guild_ready_timeout = 0.02
        await self.bot.login("test-token")

        async def nothing(**_):
            pass

        self.bot.ws = type("Socket", (), {"change_presence": staticmethod(nothing), "latency": 0.05})()
        state = self.bot._connection
        state.parse_ready({"user": user_payload(BOT_ID, "literallybot", True), "guilds": [],
                           "application": {"id": str(APP_ID), "flags": 0}})
        for guild in (self._guild(SERVER, "Home", [GENERAL, OTHER, LOG, NSFW]),
                      self._guild(OTHER_SERVER, "Away", [ELSEWHERE])):
            state.parse_guild_create(guild)
        await asyncio.wait_for(self.bot.wait_until_ready(), 10)
        if roles := self.bot.get_cog("SetRole"):
            await asyncio.wait_for(asyncio.shield(roles.startup_sync.get_task()), 10)
        async with asyncio.timeout(10):
            while self.services.published_commands is None:
                await asyncio.sleep(0.02)
        await self.settle()

    async def stop(self):
        logging.getLogger().removeHandler(self.problems)
        self.bot.ws = None
        self.config.shutdown()
        await self.bot.close()

    def _guild(self, guild_id, name, channels):
        roles = [(guild_id, "@everyone", 0, PERMISSIONS), (MEMBER_ROLE, "Member", 1, 0),
                 (ADMIN_ROLE, "Administrator", 3, 8), (BOT_ROLE, "Bot", 4, 8)]
        members = [(OWNER, []), (MEMBER, [MEMBER_ROLE]), (SECOND, []), (ADMIN, [ADMIN_ROLE]), (BOT_ID, [BOT_ROLE])]
        names = {GENERAL: "general", OTHER: "other", LOG: "log", NSFW: "adults", ELSEWHERE: "elsewhere"}
        return {
            "id": str(guild_id), "name": name, "owner_id": "1000", "member_count": len(members), "large": False,
            "unavailable": False, "emojis": [], "stickers": [], "features": [], "threads": [], "voice_states": [],
            "presences": [], "stage_instances": [], "guild_scheduled_events": [], "soundboard_sounds": [],
            "roles": [dict(id=str(rid), name=role, position=position, permissions=str(allowed), color=0, hoist=False,
                           colors={"primary_color": 0, "secondary_color": None, "tertiary_color": None},
                           managed=False, mentionable=False, flags=0) for rid, role, position, allowed in roles],
            "members": [self._member(uid, role_ids) for uid, role_ids in members],
            "channels": [dict(id=str(cid), name=names[cid], type=0, position=cid, permission_overwrites=[],
                              nsfw=cid == NSFW, parent_id=None) for cid in channels]}

    def _member(self, user_id, role_ids=(), with_user=True):
        payload = dict(roles=[str(r) for r in role_ids], joined_at="2026-01-01T00:00:00+00:00", flags=0, deaf=False,
                       mute=False, nick=None)
        if with_user:
            payload["user"] = user_payload(user_id, "literallybot" if user_id == BOT_ID else None, user_id == BOT_ID)
        return payload

    def _guild_of(self, channel_id):
        channel = self.bot.get_channel(channel_id)
        return channel.guild.id if getattr(channel, "guild", None) else None

    def post(self, content="", author=MEMBER, channel=GENERAL, reply_to=None, known_reply=True, nick=None, **fields):
        mentions = [dict(user_payload(uid, bot=uid == BOT_ID), member=self._member(uid, with_user=False))
                    for uid in (BOT_ID, MEMBER, SECOND) if f"<@{uid}>" in content]
        if reply_to is not None:
            fields.update(type=19, message_reference={"message_id": reply_to["id"], "channel_id": str(channel)})
        payload = dict(self.services.store(channel, user_payload(author), content, mentions=mentions, **fields))
        if reply_to is not None and known_reply:
            payload["referenced_message"] = reply_to
        guild_id = self._guild_of(channel)
        if guild_id:
            payload["guild_id"] = str(guild_id)
            member = self.bot.get_guild(guild_id).get_member(author)
            payload["member"] = self._member(author, [r.id for r in member.roles[1:]], with_user=False)
            payload["member"]["nick"] = nick
        self.bot._connection.parse_message_create(payload)
        return payload

    async def say(self, content="", **options):
        seen = {m["id"] for m in self.services.messages.get(options.get("channel", GENERAL), [])}
        self.last = self.post(content, **options)
        await self.settle()
        return [m["content"] for m in self.services.sent(options.get("channel", GENERAL)) if m["id"] not in seen]

    def _interact(self, kind, data, user, channel, message=None):
        guild_id = self._guild_of(channel)
        token = f"token{self.services.new_id()}"
        member = self.bot.get_guild(guild_id).get_member(user)
        payload = {"id": str(self.services.new_id()), "application_id": str(APP_ID), "type": kind, "token": token,
                   "version": 1, "data": data, "guild_id": str(guild_id), "channel_id": str(channel),
                   "channel": {"id": str(channel), "type": 0, "name": "general", "position": 0,
                               "permission_overwrites": [], "nsfw": False, "parent_id": None,
                               "permissions": str(member.guild_permissions.value)},
                   "member": {**self._member(user, [r.id for r in member.roles[1:]]),
                              "permissions": str(member.guild_permissions.value)},
                   "app_permissions": "8", "locale": "en-US", "entitlements": [], "context": 0,
                   "authorizing_integration_owners": {}, "attachment_size_limit": 10_000_000}
        if message is not None:
            payload["message"] = message
        self.bot._connection.parse_interaction_create(payload)
        return token

    async def interact(self, kind, data, user=OWNER, channel=GENERAL, message=None):
        token = self._interact(kind, data, user, channel, message)
        await self.settle()
        return self.services.responses.get(token, [])

    async def slash(self, name, user=OWNER, channel=GENERAL, **options):
        types = {bool: 5, int: 4, str: 3}
        return await self.interact(2, {"id": "1", "name": name, "type": 1, "options": [
            {"name": key, "type": types[type(value)], "value": value} for key, value in options.items()]}, user, channel)

    def _pending(self):
        ignored = ("Loop._loop", "timeout_task_impl", "delete.<locals>.delete")
        return [task for task in asyncio.all_tasks() if task is not asyncio.current_task()
                and not any(name in task.get_coro().__qualname__ for name in ignored)]

    async def settle(self, timeout=15):
        deadline = time.monotonic() + timeout
        while pending := self._pending():
            assert time.monotonic() < deadline, f"still busy: {pending}"
            await asyncio.wait(pending, timeout=0.05)

    async def reminders_due(self, seconds, monkeypatch):
        self.clock_offset += seconds
        real = time.time
        with monkeypatch.context() as patch:
            patch.setattr(time, "time", lambda: real() + self.clock_offset)
            task = self.bot.get_cog("Reminders").check_reminders
            await task.coro(self.bot.get_cog("Reminders"))
            await self.settle()

    def dm(self, user):
        return self.services.sent(self.services.dms.get(user, 0))

    def saved(self, name):
        self.config.flush()
        return json.loads((Path("configs") / f"{name}.json").read_text())


@pytest_asyncio.fixture
async def launch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("cogs", "core"):
        (tmp_path / name).symlink_to(ROOT / name)
    for name in ("XAI", "OPENAI", "ANTHROPIC", "OPENROUTER"):
        monkeypatch.delenv(f"{name}_API_KEY", raising=False)
    (tmp_path / "configs").mkdir()
    worlds = []

    with FakeServices() as services:
        monkeypatch.setattr(discord.http.Route, "BASE", services.url)

        async def start(documents=None, messages=()):
            for channel, content, fields in messages:
                services.store(channel, user_payload(MEMBER), content, **fields)
            if not worlds:
                documents = {"global": {
                    "superadmins": [OWNER],
                    "XAI_API_KEY": "test-key",
                    "ai_providers": {"xai": {"name": "xAI", "base_url": services.url + "/v1",
                                             "default_model": "grok-test", "models": {"grok-test": {}}}}},
                    **(documents or {})}
            for name, document in (documents or {}).items():
                Path("configs", f"{name}.json").write_text(json.dumps(document))
            sys.modules.pop("bot", None)
            module = importlib.import_module("bot")
            monkeypatch.setattr(module, "limit_shutdown_time", lambda: None)
            world = World(services, module.bot, module)
            worlds.append(world)
            await world.start()
            return world

        yield start
        for world in worlds:
            if not world.bot.is_closed():
                await world.stop()


@pytest_asyncio.fixture
async def world(launch):
    running = await launch()
    yield running
    await running.settle()
    assert not running.problems.found, "\n".join(running.problems.found)
