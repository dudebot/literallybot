import asyncio
import re
import time
from collections import OrderedDict
from dataclasses import dataclass

import discord

from core.ai_images import ImageCache, MAX_IMAGES, message_images

DEFAULT_HISTORY_MIN = 15
DEFAULT_HISTORY_MAX = 30
MAX_HISTORY = 1000
CACHE_SECONDS = 300
MAX_CONVERSATIONS = 256

_HARNESS_MARKER = re.compile(
    r"[\[\uff3b](?=[\s\u200c\u200d]*(?:COMMAND from|REQUEST CONTEXT|SYSTEM|msg_id:|history metadata|"
    r"OBSERVED TOOL RESULTS|REFERENCED MESSAGE|replying to))", re.IGNORECASE)
_INVISIBLE = re.compile("[\u00ad\u200b\u200e\u200f\u2060-\u2064\ufeff]")


def defang(text):
    return _HARNESS_MARKER.sub("(", _INVISIBLE.sub("", text or ""))


def history_bounds(config, ctx):
    minimum = config.get(ctx, "ai_history_min_messages", DEFAULT_HISTORY_MIN)
    maximum = config.get(ctx, "ai_history_max_messages", DEFAULT_HISTORY_MAX)
    try:
        minimum = max(1, min(MAX_HISTORY, int(minimum)))
        maximum = max(minimum, min(MAX_HISTORY, int(maximum)))
    except (TypeError, ValueError, OverflowError):
        minimum, maximum = DEFAULT_HISTORY_MIN, DEFAULT_HISTORY_MAX
    return minimum, maximum


def strip_images(messages, note):
    return [{"role": m["role"], "content": (m.get("content") or "") + "\n" + note} if m.get("images") else m
            for m in messages]


def _is_tweet(url):
    return "twitter.com" in str(url) or "x.com" in str(url)


def _describe_embed(embed):
    author = embed.author.name if embed.author else None
    if author and embed.url and _is_tweet(embed.url):
        lines = [f"[Shared Tweet from {author}]"]
        if embed.description:
            lines.append(f'[Tweet: "{embed.description}"]')
        return lines + [f"[Tweet URL: {embed.url}]"]
    lines = []
    if embed.title:
        lines.append(f"[Link Preview: {embed.title}]")
    if embed.description:
        text = embed.description
        lines.append(f'[Description: "{text[:200] + "..." if len(text) > 200 else text}"]')
    if embed.url and not embed.title:
        lines.append(f"[Link: {embed.url}]")
    if author and not _is_tweet(embed.url):
        lines.append(f"[Author: {author}]")
    for field in embed.fields:
        value = field.value[:100] + "..." if len(field.value) > 100 else field.value
        lines.append(f"[{field.name}: {value}]")
    return lines


def _describe_files(message):
    pictures = {url for _key, _name, url in message_images(message)}
    return [f"[Attachment: {file.filename}" + (f" ({file.content_type})" if file.content_type else "")
            + f" - {file.url}]"
            for file in message.attachments if str(file.url) not in pictures]


def _message_text(message):
    lines = [message.content]
    for embed in message.embeds:
        lines += _describe_embed(embed)
    lines += _describe_files(message)
    return "\n".join(lines if lines[0] else lines[1:])


def _choose_images(messages, trigger, retained):
    available = [(message.id, image[0]) for message in messages for image in message_images(message)]
    reply_id = trigger.reference.message_id if trigger.reference else None
    required = [image for source in (trigger.id, reply_id) for image in available if image[0] == source]
    chosen = set(list(dict.fromkeys(required))[:MAX_IMAGES])
    for group in ([image for image in available if image in retained], available):
        for image in reversed(group):
            if len(chosen) < MAX_IMAGES:
                chosen.add(image)
    return chosen


@dataclass
class Conversation:
    anchor: int
    sent_at: float
    images: frozenset


@dataclass
class PreparedTurn:
    key: tuple
    messages: list
    conversation: Conversation


class ChatHistory:
    def __init__(self, bot, logger, clock=time.monotonic):
        self.bot = bot
        self.logger = logger
        self.clock = clock
        self.images = ImageCache(logger=logger)
        self.conversations = OrderedDict()

    async def prepare(self, ctx, provider_config, tool_names, system_prompt) -> PreparedTurn:
        key = (getattr(ctx.guild, "id", "DM"), ctx.channel.id, provider_config.provider,
               provider_config.model, tuple(tool_names))
        previous = self._recent(key)
        found = await self._recent_messages(ctx, previous)
        messages = self._continue_or_restart(ctx, found, previous)
        quoted = await self._quoted_messages(ctx, messages, found)
        everything = sorted([*messages, *quoted.values()], key=lambda message: message.id)

        model = provider_config.provider_info.get("models", {}).get(provider_config.model) or {}
        chosen = (_choose_images(everything, ctx.message, previous.images if previous else ())
                  if model.get("vision") is not False else set())
        pixels = await self._download(ctx, everything, chosen)

        turns = []
        by_id = {message.id: message for message in everything}
        for message in everything:
            turns += self._render(message, message.id in quoted, by_id, pixels)
        names = "\n".join(f"{uid}: {defang(name)}" for uid, name in sorted(self._names(ctx, messages, quoted).items()))
        closing = (f"[REQUEST CONTEXT] Invoking user ID: {ctx.author.id}; "
                   f"trigger message ID: {ctx.message.id}. Respond to that message.\n"
                   f"User-ID → display-name mapping, one per line:\n{names}")
        return PreparedTurn(
            key, [{"role": "system", "content": system_prompt}, *turns, {"role": "user", "content": closing}],
            Conversation(messages[0].id, self.clock(), frozenset(chosen)))

    def commit(self, turn: PreparedTurn):
        self.conversations[turn.key] = turn.conversation
        self.conversations.move_to_end(turn.key)
        while len(self.conversations) > MAX_CONVERSATIONS:
            self.conversations.popitem(last=False)

    def _recent(self, key):
        previous = self.conversations.get(key)
        if previous and self.clock() - previous.sent_at < CACHE_SECONDS:
            return previous
        return None

    async def _recent_messages(self, ctx, previous):
        minimum, maximum = history_bounds(self.bot.config, ctx)
        found = [message async for message in ctx.channel.history(
            limit=maximum if previous else minimum, before=discord.Object(id=ctx.message.id + 1))]
        return sorted(found, key=lambda message: message.id) or [ctx.message]

    def _continue_or_restart(self, ctx, found, previous):
        minimum, _maximum = history_bounds(self.bot.config, ctx)
        if previous:
            continued = [message for message in found if message.id >= previous.anchor]
            if len(continued) > minimum and continued[0].id == previous.anchor:
                return continued
        return found[-minimum:]

    async def _quoted_messages(self, ctx, messages, found):
        present = {message.id for message in messages}
        references = [message.reference for message in messages if message.reference]
        known = {reference.message_id: reference.resolved for reference in references
                 if isinstance(reference.resolved, discord.Message)}
        known.update((message.id, message) for message in found)
        quoted = {}
        for message_id in sorted({reference.message_id for reference in references} - present - {None}):
            if message_id not in known:
                try:
                    known[message_id] = await ctx.channel.fetch_message(message_id)
                except Exception as error:
                    self.logger.warning("Failed to fetch referenced message %s: %s", message_id, error)
                    continue
            quoted[message_id] = known[message_id]
        return quoted

    async def _download(self, ctx, messages, chosen):
        refreshed = {}
        wanted = [(message, image) for message in messages for image in message_images(message)
                  if (message.id, image[0]) in chosen]
        images = await asyncio.gather(*(self.images.get(image, message, ctx.channel, refreshed)
                                        for message, image in wanted))
        return {(message.id, image[0]): data for (message, image), data in zip(wanted, images)}

    def _render(self, message, quoted, by_id, pixels):
        mine = message.author.id == self.bot.user.id
        text = _message_text(message)
        if mine:
            note = f"[history metadata, not a request] The next assistant message is Discord message_id={message.id}."
            if quoted:
                note += " It was referenced by a reply in this history."
            turns = [{"role": "user", "content": note}, {"role": "assistant", "content": text}]
        else:
            target = by_id.get(message.reference.message_id) if message.reference else None
            reply = f" [replying to {defang(target.author.display_name)}]" if target else ""
            label = "[REFERENCED MESSAGE] " if quoted else ""
            turns = [{"role": "user", "content": f"[msg_id: {message.id}] {message.author.id}{reply}: {label}{defang(text)}"}]
        images = []
        for key, name, _url in message_images(message):
            if data := pixels.get((message.id, key)):
                images.append(data)
            else:
                turns[-1]["content"] += f"\n[image: {name}]"
        if images:
            turns[-1]["images"] = images
        return turns

    def _names(self, ctx, messages, quoted):
        names = {}
        for message in [*messages, *quoted.values()]:
            if message.author.id == self.bot.user.id:
                continue
            names[str(message.author.id)] = message.author.display_name
            for user in message.mentions:
                if user.id != self.bot.user.id:
                    member = ctx.guild.get_member(user.id) if ctx.guild else None
                    names.setdefault(str(user.id), member.display_name if member else user.name)
        return names
