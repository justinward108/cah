"""Discord UI Views and interactive controls for Cards Against Discord."""
from __future__ import annotations

from typing import Awaitable, Callable

import discord

from .engine import GameError, GameSession, RoundResult

OnJudgingCallback = Callable[[discord.abc.Messageable, GameSession], Awaitable[None]]
OnWinnerCallback = Callable[[discord.abc.Messageable, GameSession, RoundResult], Awaitable[None]]


def _truncate(text: str, max_len: int = 95) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


class HandSelect(discord.ui.Select):
    def __init__(
        self,
        session: GameSession,
        player_id: int,
        channel: discord.abc.Messageable,
        on_ready_for_judging: OnJudgingCallback,
    ) -> None:
        self.session = session
        self.player_id = player_id
        self.channel = channel
        self.on_ready_for_judging = on_ready_for_judging

        hand = session.players[player_id].hand
        options = [
            discord.SelectOption(
                label=f"{idx + 1}. {_truncate(card, 90)}",
                value=str(idx),
            )
            for idx, card in enumerate(hand[:25])
        ]
        super().__init__(
            placeholder="Pick a white card to submit…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.player_id:
            await interaction.response.send_message(
                "This hand belongs to another player.", ephemeral=True
            )
            return
        try:
            card_index = int(self.values[0])
            card_text, all_in = self.session.submit_card(self.player_id, card_index)
        except GameError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        self.disabled = True
        await interaction.response.edit_message(
            content=f"Submitted: **{card_text}**",
            view=self.view,
        )

        submitted = len(self.session.submissions)
        needed = len(self.session.expected_submitters())
        if all_in:
            await self.on_ready_for_judging(self.channel, self.session)
        else:
            await self.channel.send(
                f"{interaction.user.mention} locked in a card ({submitted}/{needed})."
            )


class HandSelectView(discord.ui.View):
    def __init__(
        self,
        session: GameSession,
        player_id: int,
        channel: discord.abc.Messageable,
        on_ready_for_judging: OnJudgingCallback,
    ) -> None:
        super().__init__(timeout=600)
        self.add_item(HandSelect(session, player_id, channel, on_ready_for_judging))


class RoundActionView(discord.ui.View):
    """Attached to the public Black Card post so players can submit privately without DMs."""

    def __init__(
        self,
        session: GameSession,
        channel: discord.abc.Messageable,
        on_ready_for_judging: OnJudgingCallback,
    ) -> None:
        super().__init__(timeout=None)
        self.session = session
        self.channel = channel
        self.on_ready_for_judging = on_ready_for_judging

    @discord.ui.button(label="Play a White Card", style=discord.ButtonStyle.primary)
    async def play_card(
        self, interaction: discord.Interaction, _button: discord.ui.Button
    ) -> None:
        uid = interaction.user.id
        if not self.session.active or self.session.phase != "submitting":
            await interaction.response.send_message(
                "This round is no longer accepting submissions.", ephemeral=True
            )
            return
        if uid not in self.session.players:
            await interaction.response.send_message(
                "You're not in this game yet — run `/join` to jump in!", ephemeral=True
            )
            return
        if uid == self.session.card_czar_id:
            await interaction.response.send_message(
                "You're the **Card Czar** this round! Sit tight and judge once cards are in.",
                ephemeral=True,
            )
            return
        if uid in self.session.submissions:
            await interaction.response.send_message(
                "You already submitted a card for this round.", ephemeral=True
            )
            return

        hand = self.session.players[uid].hand
        lines = "\n".join(f"**{i + 1}.** {card}" for i, card in enumerate(hand))
        view = HandSelectView(
            self.session, uid, self.channel, self.on_ready_for_judging
        )
        await interaction.response.send_message(
            f"**Black Card:** {self.session.black_card}\n\n"
            f"**Your Hand:**\n{lines}",
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="Reveal & Judge Early", style=discord.ButtonStyle.secondary)
    async def reveal_early(
        self, interaction: discord.Interaction, _button: discord.ui.Button
    ) -> None:
        uid = interaction.user.id
        is_admin = (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        )
        if uid != self.session.card_czar_id and not is_admin:
            await interaction.response.send_message(
                "Only the Card Czar or a server moderator can reveal early.",
                ephemeral=True,
            )
            return
        try:
            self.session.begin_judging()
        except GameError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message("Revealing submitted cards!", ephemeral=True)
        await self.on_ready_for_judging(self.channel, self.session)


class CzarSelect(discord.ui.Select):
    def __init__(
        self,
        session: GameSession,
        channel: discord.abc.Messageable,
        on_winner_picked: OnWinnerCallback,
    ) -> None:
        self.session = session
        self.channel = channel
        self.on_winner_picked = on_winner_picked

        options = [
            discord.SelectOption(
                label=f"Option {idx + 1}: {_truncate(card_text, 85)}",
                value=str(idx),
            )
            for idx, (_, card_text) in enumerate(session.judging_order[:25])
        ]
        super().__init__(
            placeholder="Card Czar: choose the winning card…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            choice_idx = int(self.values[0])
            result = self.session.pick_winner(interaction.user.id, choice_idx)
        except GameError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        self.disabled = True
        await interaction.response.edit_message(view=self.view)
        await self.on_winner_picked(self.channel, self.session, result)


class CzarJudgeView(discord.ui.View):
    def __init__(
        self,
        session: GameSession,
        channel: discord.abc.Messageable,
        on_winner_picked: OnWinnerCallback,
    ) -> None:
        super().__init__(timeout=None)
        self.add_item(CzarSelect(session, channel, on_winner_picked))
