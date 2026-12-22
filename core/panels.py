import discord
from discord import app_commands


PANEL_SLASH_PERMISSIONS = discord.Permissions(manage_messages=True)


def panel_slash_pin():
    return app_commands.default_permissions(manage_messages=True)


class InvokerOnlyView:
    panel_command = None
    message = None
    invoker_id = None

    @property
    def rejection_text(self) -> str:
        if self.panel_command:
            return (f"This panel isn't yours — run {self.panel_command} "
                    f"to open your own.")
        return "This panel isn't yours."

    @property
    def expiry_text(self):
        if self.panel_command:
            return f"Panel expired — run {self.panel_command} again."
        return None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(
                self.rejection_text, ephemeral=True)
            return False
        return True

    def _all_children(self):
        walk = getattr(self, "walk_children", None)
        return walk() if callable(walk) else self.children

    async def on_timeout(self):
        for child in self._all_children():
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is None:
            return
        try:
            text = self.expiry_text
            if text is None:
                await self.message.edit(view=self)
            else:
                await self.message.edit(content=text, view=self)
        except discord.HTTPException:
            pass


def select_page(panel, items):
    last = max(0, (len(items) - 1) // 25)
    page = panel.select_index = min(getattr(panel, "select_index", 0), last)
    if last:
        for label, offset in (("Previous", -1), ("Next", 1)):
            button = discord.ui.Button(label=label, row=2,
                                       disabled=not 0 <= page + offset <= last)

            async def move(interaction, offset=offset):
                panel.select_index = page + offset
                panel.selected = None
                panel.confirming = False
                await panel.rerender(interaction)

            button.callback = move
            panel.add_item(button)
    return items[page * 25:(page + 1) * 25]
