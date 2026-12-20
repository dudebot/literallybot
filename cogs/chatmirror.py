"""Forward new member posts between explicitly configured text channels."""
import discord
from discord import app_commands
from discord.ext import commands

from core.messages import recursive_split
from core.panels import InvokerOnlyView, panel_slash_pin
from core.permissions import is_superadmin


def validate(source, target, actor=None):
    for channel in (source, target):
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Select two available text channels.")
    if source.id == target.id:
        raise ValueError("Choose a different target channel.")
    for channel in (source, target):
        guild = channel.guild
        for member in ([guild.me, guild.get_member(actor)] if actor else [guild.me]):
            perms = channel.permissions_for(member) if member else None
            if not perms or not perms.view_channel or (
                    channel is target and not perms.send_messages):
                raise ValueError(f"Check access to #{channel.name}. Both you and the bot "
                                 "must see both channels and be able to post in the target.")


class Picker(discord.ui.Select):
    def __init__(self, panel, row, label, choices, selected):
        # Reserve the last option for paging on large servers.
        offset = panel.offsets[row]
        options = [discord.SelectOption(label=f"{label} · {name}"[:100], value=str(key),
                                        default=key == selected)
                   for key, name in choices[offset:offset + 24]]
        if len(choices) > 24:
            options.append(discord.SelectOption(label="More choices…" if offset + 24 < len(choices)
                                                else "First page", value="next"))
        if not options:
            options = [discord.SelectOption(label="No available channels", value="none")]
        super().__init__(row=row, placeholder=label, options=options)
        self.count = len(choices)

    async def callback(self, interaction):
        panel = self.view
        value = self.values[0]
        if value == "next":
            start = panel.offsets[self.row] + 24
            panel.offsets[self.row] = start if start < self.count else 0
        elif value != "none":
            panel.ids[self.row] = int(value)
            if self.row in (0, 2):
                panel.ids[self.row + 1] = None
                panel.offsets[self.row + 1] = 0
        await panel.refresh(interaction)


class MirrorPanel(InvokerOnlyView, discord.ui.View):
    panel_command = "/chatmirror"

    def __init__(self, cog, user, channel):
        super().__init__(timeout=300)
        self.cog = cog
        self.invoker_id = user.id
        self.ids = [channel.guild.id, channel.id] * 2
        self.offsets = [0] * 4

    async def interaction_check(self, interaction):
        if not await super().interaction_check(interaction):
            return False
        if not is_superadmin(interaction):
            await interaction.response.send_message("Superadmin access required.", ephemeral=True)
            return False
        return True

    def render(self):
        for child in list(self.children):
            if isinstance(child, Picker):
                self.remove_item(child)
        bot = self.cog.bot
        guilds = [(g.id, g.name) for g in bot.guilds if g.get_member(self.invoker_id)]
        lines = ["**Chat mirror** · New member posts and attachment links"]
        for row, label in ((0, "Source"), (2, "Target")):
            gid, cid = self.ids[row:row + 2]
            guild = bot.get_guild(gid)
            member = guild.get_member(self.invoker_id) if guild else None
            channels = [(c.id, f"#{c.name} · {c.category or 'Uncategorized'}")
                        for c in guild.text_channels if c.permissions_for(member).view_channel
                        ] if member else []
            self.add_item(Picker(self, row, label + " server", guilds, gid))
            self.add_item(Picker(self, row + 1, label + " channel", channels, cid))
            lines.append(f"**{label}**  {guild} / {dict(channels).get(cid, 'Choose a channel')}")
        pair = self.ids[1::2]
        active = pair in self.cog.routes()
        self.remove.disabled = not active
        self.save.disabled = active or None in pair or pair[0] == pair[1]
        if active:
            lines.append("This mirror is active.")
        elif pair[0] == pair[1]:
            lines.append("Pick a different source or target to start.")
        else:
            lines.append("Everyone who can read the target will see copied posts.")
        return "\n".join(lines)

    async def refresh(self, interaction, note=""):
        await interaction.response.edit_message(content=self.render() + note, view=self)

    @discord.ui.button(label="Save", style=discord.ButtonStyle.success, row=4)
    async def save(self, interaction, button):
        try:
            warn = self.cog.add(*self.ids[1::2], self.invoker_id)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await self.refresh(interaction, "\nSaved.")
        if warn:
            await interaction.followup.send(
                "Saved. This copies age-restricted posts into a channel without an age restriction.",
                ephemeral=True)

    @discord.ui.button(label="Remove", style=discord.ButtonStyle.danger, row=4)
    async def remove(self, interaction, button):
        self.cog.remove(self.ids[1::2])
        await self.refresh(interaction, "\nMirror removed.")

    @discord.ui.button(label="List mirrors", row=4)
    async def listing(self, interaction, button):
        lines = [f"<#{a}> → <#{b}>  ·  `{a} {b}`" for a, b in self.cog.routes()]
        await interaction.response.defer(ephemeral=True)
        for chunk in recursive_split("\n".join(lines) or "No active mirrors."):
            await interaction.followup.send(chunk, ephemeral=True)


class ChatMirror(commands.Cog):
    """Manage one-way chat mirrors across servers."""

    def __init__(self, bot):
        self.bot = bot

    def routes(self):
        return self.bot.config.get_global("chat_mirrors", [])

    def add(self, source, target, actor):
        origin, destination = self.bot.get_channel(source), self.bot.get_channel(target)
        validate(origin, destination, actor)
        routes = self.routes()
        if [source, target] in routes:
            raise ValueError("That mirror already exists.")
        self.bot.config.set_global("chat_mirrors", routes + [[source, target]])
        return origin.is_nsfw() and not destination.is_nsfw()

    def remove(self, pair):
        self.bot.config.set_global("chat_mirrors", [p for p in self.routes() if p != pair])

    @app_commands.command(name="chatmirror", description="Set up or remove a one-way chat mirror")
    @app_commands.guild_only()
    @panel_slash_pin()
    @app_commands.check(is_superadmin)
    async def chatmirror(self, interaction: discord.Interaction):
        panel = MirrorPanel(self, interaction.user, interaction.channel)
        await interaction.response.send_message(panel.render(), view=panel, ephemeral=True)
        panel.message = await interaction.original_response()

    @commands.command(name="chatmirror", hidden=True)
    @commands.guild_only()
    @commands.check(is_superadmin)
    async def mirror_prefix(self, ctx, action="", source: int = 0, target: int = 0):
        """Open the panel privately or remove a stale route by channel IDs."""
        if action == "remove":
            if [source, target] not in self.routes():
                await ctx.send("No saved mirror matches those IDs.", delete_after=10)
                return
            self.remove([source, target])
            await ctx.send("Mirror removed.", delete_after=10)
            return
        panel = MirrorPanel(self, ctx.author, ctx.channel)
        try:
            panel.message = await ctx.author.send(panel.render(), view=panel)
        except discord.Forbidden:
            await ctx.send("Enable direct messages or use /chatmirror.", delete_after=15)

    @commands.Cog.listener()
    async def on_message(self, message):
        if not message.guild or message.author.bot or message.webhook_id or message.is_system():
            return
        for source, target in self.routes():
            if source != message.channel.id:
                continue
            channel = self.bot.get_channel(target)
            try:
                validate(message.channel, channel)
                header = (f"**{discord.utils.escape_markdown(message.author.display_name)}** · "
                          f"{message.guild.name} / #{message.channel.name} · <{message.jump_url}>")
                body = [message.content, *(a.url for a in message.attachments),
                        *(s.url for s in message.stickers)]
                for part in recursive_split("\n".join(filter(None, body)), 1500):
                    await channel.send(f"{header}\n{part}", allowed_mentions=discord.AllowedMentions.none(),
                                       suppress_embeds=True)
            except (ValueError, discord.HTTPException) as exc:
                self.bot.logger.warning("Mirror %s -> %s skipped: %s", source, target, exc)


async def setup(bot):
    await bot.add_cog(ChatMirror(bot))
