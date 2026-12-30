import json
import random
import re
import time
from pathlib import Path

import pytest

from fake_services import user_payload
from conftest import (ADMIN, BOT_ID, ELSEWHERE, GENERAL, LOG, MEMBER, MEMBER_ROLE, ADMIN_ROLE, OTHER, OWNER, SECOND,
                      SERVER)


def react(world, message, emoji="⭐", user=MEMBER, add=True):
    payload = {"user_id": str(user), "channel_id": message["channel_id"], "message_id": message["id"],
               "guild_id": str(SERVER), "emoji": {"id": None, "name": emoji}, "burst": False, "type": 0}
    if add:
        payload["member"] = world._member(user)
    state = world.bot._connection
    (state.parse_message_reaction_add if add else state.parse_message_reaction_remove)(payload)


def role_calls(world):
    return [(method, path) for method, path, _ in world.services.calls if "/roles/" in path]


async def test_starts_with_every_feature_loaded(world):
    assert world.bot.failed_cogs == []
    names = {command["name"] for command in world.services.published_commands}
    assert {"help", "aisettings", "autoresponse", "media", "role", "counter", "honeypot", "logsettings", "cogs",
            "config", "chatmirror"} <= names


async def test_dice(world):
    assert re.fullmatch(r"🎲 You rolled: \d+, \d+ \(Sum: \d+\)", (await world.say("!2d20"))[0])
    assert re.fullmatch(r"🎲 You rolled: [1-6]", (await world.say("!dice"))[0])
    assert (await world.say("!101d6")) == ["Too many dice. Please roll 100 or fewer dice."]
    assert "You rolled" not in (await world.say("!0d6"))[0]


async def test_random_and_order_understand_or(world):
    random.seed(1)
    picks = {(await world.say("!random tea, coffee or juice"))[0] for _ in range(12)}
    assert picks <= {"tea", "coffee", "juice"} | {p for p in picks if p.startswith("All of these options are terrible")}
    assert len(picks) > 1
    ordered = (await world.say("!order a or b or c"))[0]
    assert sorted(re.findall(r"\d\) (\w)", ordered)) == ["a", "b", "c"]


async def test_oracle(world):
    random.seed(1)
    assert {(await world.say("!should we"))[0] for _ in range(12)} == {"Yes", "No"}


@pytest.mark.parametrize("text, seconds", [
    ("10 minutes", 600), ("3h", 10800), ("1d12h", 129600), ("2 hours and 5 minutes", 7500)])
async def test_reminder_arrives_by_dm_and_can_be_snoozed(world, monkeypatch, text, seconds):
    assert (await world.say(f"!remindme {text} check the oven"))[0].startswith("Reminder set")
    await world.reminders_due(seconds - 30, monkeypatch)
    assert world.dm(MEMBER) == []
    await world.reminders_due(60, monkeypatch)
    reminder = world.dm(MEMBER)[0]
    assert reminder["content"] == "Reminder: check the oven"
    buttons = [b["custom_id"] for row in reminder["components"] for b in row["components"]]
    assert buttons[0].startswith("remsnooze:600:") and f"remsnooze:{seconds * 2}:{seconds}" in buttons
    await world.reminders_due(60, monkeypatch)
    assert len(world.dm(MEMBER)) == 1


async def test_snooze_button_from_before_a_restart_still_works(world):
    button = {"type": 2, "style": 2, "label": "1h", "custom_id": "remsnooze:3600:7200"}
    message = world.services.store(GENERAL, user_payload(BOT_ID, bot=True), "Reminder: feed the cat",
                                   components=[{"type": 1, "components": [button]}])
    await world.interact(3, {"custom_id": "remsnooze:3600:7200", "component_type": 2}, MEMBER, message=message)
    saved = world.config.get_global("reminders")
    assert [(r["user_id"], r["text"], r["delay"]) for r in saved] == [(MEMBER, "feed the cat", 7200)]
    assert abs(saved[0]["timestamp"] - time.time() - 3600) < 30


async def test_reminder_is_retried_after_a_discord_outage(world, monkeypatch):
    await world.say("!remindme 1m stretch")
    world.services.deny("POST", "/users/@me/channels", status=400, code=0)
    await world.reminders_due(90, monkeypatch)
    world.services.denials.clear()
    await world.reminders_due(10, monkeypatch)
    assert [m["content"] for m in world.dm(MEMBER)] == ["Reminder: stretch"]


async def test_reminder_refuses_nonsense(world):
    for bad in ("!remindme", "!remindme soon do it", "!remindme 10m"):
        assert "Usage" in (await world.say(bad))[0]
    assert not world.config.get_global("reminders")


async def test_autoresponse_first_match_wins_and_can_delete(world):
    world.config.set(SERVER, "auto_responses", [
        {"triggers": ["ping me"], "responses": ["full"]},
        {"triggers": ["ping"], "responses": ["contains"], "match": "contains", "auto_delete": True},
        {"triggers": [r"\bcat\b"], "responses": ["regex"], "match": "regex"}])
    assert await world.say("PING ME") == ["full"]
    assert await world.say("shopping list") == ["contains"]
    assert world.services.find(GENERAL, world.last["id"]) is None
    assert await world.say("my Cat sat") == ["regex"]
    assert await world.say("concatenate") == []
    assert await world.say("ping me", channel=ELSEWHERE) == []


async def test_counting_channel_enforces_the_next_number(world):
    assert "Strict counting enabled" in (await world.say("!counter enable", author=ADMIN, channel=OTHER))[0]

    async def kept(text):
        await world.say(text, channel=OTHER)
        return world.services.find(OTHER, world.last["id"]) is not None

    assert [await kept(text) for text in ("1", "2", "4", "hello", "3")] == [True, True, False, False, True]


async def test_counting_without_delete_permission_marks_mistakes(world):
    await world.say("!counter enable", author=ADMIN, channel=OTHER)
    world.services.deny("DELETE", f"/channels/{OTHER}/messages/")
    await world.say("1", channel=OTHER)
    await world.say("5", channel=OTHER)
    assert [r["emoji"]["name"] for r in world.last["reactions"]] == ["❌"]
    await world.say("2", channel=OTHER)
    assert world.last["reactions"] == []


async def test_fixing_a_wrong_count_by_editing_clears_the_mark(world):
    await world.say("!counter enable", author=ADMIN, channel=OTHER)
    world.services.deny("DELETE", f"/channels/{OTHER}/messages/\\d+$")
    await world.say("1", channel=OTHER)
    await world.say("5", channel=OTHER)
    wrong = world.last
    wrong["content"] = "2"
    world.services.find(OTHER, wrong["id"])["content"] = "2"
    world.bot._connection.parse_message_update(wrong)
    await world.settle()
    assert world.services.find(OTHER, wrong["id"])["reactions"] == []


async def test_missing_reaction_role_emoji_comes_back_at_startup(launch):
    world = await launch({str(SERVER): {"emoji_role_toggles": [
        {"channel_id": GENERAL, "message_id": 111, "emoji": "⭐", "role_id": MEMBER_ROLE}]}},
        messages=[(GENERAL, "react here", {"id": "111"})])
    await world.settle()
    assert [r["emoji"]["name"] for r in world.services.find(GENERAL, 111)["reactions"]] == ["⭐"]


async def test_reaction_role_is_given_and_taken(world):
    target = world.post("react for a role")
    world.config.set(SERVER, "emoji_role_toggles", [
        {"channel_id": GENERAL, "message_id": int(target["id"]), "emoji": "⭐", "role_id": MEMBER_ROLE},
        {"channel_id": GENERAL, "message_id": int(target["id"]), "emoji": "👑", "role_id": ADMIN_ROLE}])
    react(world, target)
    await world.settle()
    react(world, target, add=False)
    react(world, target, emoji="👑")
    await world.settle()
    path = f"/guilds/{SERVER}/members/{MEMBER}/roles/{MEMBER_ROLE}"
    assert role_calls(world) == [("PUT", path), ("DELETE", path)]


async def test_old_reaction_role_settings_are_upgraded(launch):
    world = await launch({str(SERVER): {"emoji_role_toggles": {"111": {"⭐": MEMBER_ROLE}}, "keep_me": [1]}})
    react(world, {"id": "111", "channel_id": str(GENERAL)})
    await world.settle()
    assert role_calls(world)[0][0] == "PUT"
    saved = world.saved(SERVER)
    assert saved["emoji_role_toggles"][0]["role_id"] == MEMBER_ROLE and saved["keep_me"] == [1]


async def test_media_clip_by_short_name(world):
    library = Path("media", str(SERVER))
    library.mkdir(parents=True)
    (library / "airhorn.mp3").write_bytes(b"noise")
    await world.say("!air")
    assert world.services.sent(GENERAL)[-1]["attachments"][0]["filename"] == "airhorn.mp3"
    assert await world.say("!air", channel=ELSEWHERE) == []


async def test_points_and_leaderboard(world):
    await world.say(f"!add_points <@{MEMBER}> 50", author=ADMIN)
    await world.say(f"!set_points <@{SECOND}> 70", author=ADMIN)
    assert await world.say("!points") == ["You have **50** points"]
    assert await world.say("!points", channel=ELSEWHERE) == ["You have **50** points"]
    await world.say("!leaderboard 1")
    board = world.services.sent(GENERAL)[-1]["embeds"][0]
    assert "user3" in board["description"] and "user2" not in board["description"]
    assert board["footer"]["text"] == "Your rank: #2 with 50 points"


async def test_members_cannot_use_admin_commands(world):
    for command in (f"!add_points <@{MEMBER}> 50", "!counter enable", "!aisettings", "!config", "!restart", "!cogs"):
        assert (await world.say(command))[0].startswith("Command denied."), command
    assert await world.say("!points") == ["You have **0** points"]
    for name in ("aisettings", "autoresponse", "logsettings", "config", "cogs", "chatmirror"):
        assert "denied" in str(await world.slash(name, user=MEMBER)), name


async def test_mirror_copies_posts_with_credit_and_without_pings(world):
    world.config.set_global("chat_mirrors", [[GENERAL, ELSEWHERE]])
    await world.say("@everyone look", author=MEMBER)
    copy = world.services.sent(ELSEWHERE)[-1]
    assert "user2" in copy["content"] and "discord.com/channels" in copy["content"] and "look" in copy["content"]
    assert copy["allowed_mentions"] == {"parse": []}


async def test_honeypot_assigns_role_cleans_up_and_reports(world):
    world.config.set(SERVER, "honeypot", {"enabled": True, "channel_id": OTHER, "role_id": MEMBER_ROLE, "minutes": 60})
    await world.say("free nitro", author=SECOND, channel=OTHER)
    assert ("PUT", f"/guilds/{SERVER}/members/{SECOND}/roles/{MEMBER_ROLE}") in role_calls(world)
    assert world.services.find(OTHER, world.last["id"]) is None
    assert any("Honeypot" in m["content"] for m in world.services.sent(LOG))


async def test_help_hides_what_you_cannot_run(world):
    everyone = json.dumps(await world.slash("help", user=MEMBER))
    operator = json.dumps(await world.slash("help", user=OWNER))
    assert "remindme" in everyone and "restart" not in everyone and "restart" in operator


async def test_a_crash_answers_the_person_and_is_logged(world):
    world.config.set_global("reminders", 5)
    assert (await world.say("!remindme 5m hi"))[0].startswith("❌ Something went wrong")
    assert world.problems.found
    world.problems.found.clear()


async def test_first_start_gives_the_application_owner_control(launch):
    world = await launch({"global": {}})
    assert world.config.get_global("superadmins") == [OWNER]


async def test_disabled_feature_stays_off(launch):
    world = await launch({"global": {"disabled_cogs": ["rng", "control"], "superadmins": [OWNER]}})
    assert await world.say("!2d20") == [] and world.bot.get_cog("RNG") is None
    assert world.bot.get_cog("Control") is not None
