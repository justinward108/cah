"""Discord bot entrypoint, slash commands, and round orchestration."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import sys

import discord
from discord import app_commands

from .config import Settings, load_settings
from .database import CardDatabase
from .engine import GameError, GameManager, GameSession, RoundResult
from .views import CzarJudgeView, RoundActionView

logger = logging.getLogger("cah")


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)


class CAHBot(discord.Client):
    def __init__(self, settings: Settings, db: CardDatabase) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.settings = settings
        self.db = db
        self.games = GameManager(
            db=db,
            default_hand_size=settings.default_hand_size,
            default_timer_seconds=settings.default_timer_seconds,
            default_points_to_win=settings.points_to_win,
        )
        self.tree = app_commands.CommandTree(self)
        self._round_tasks: dict[int, asyncio.Task[None]] = {}
        self._register_commands()

    async def setup_hook(self) -> None:
        if self.settings.dev_guild_id is not None:
            guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info(
                "Synced %d slash commands to dev guild %s",
                len(synced),
                self.settings.dev_guild_id,
            )
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d global slash commands", len(synced))

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (id=%s)", self.user, getattr(self.user, "id", "?"))

    async def post_round(
        self, channel: discord.abc.Messageable, session: GameSession
    ) -> None:
        czar_mention = f"<@{session.card_czar_id}>"
        embed = discord.Embed(
            title=f"Round {session.round_number} — Black Card",
            description=f"### {session.black_card}",
            color=discord.Color.dark_theme(),
        )
        embed.add_field(name="Card Czar", value=czar_mention, inline=True)
        embed.add_field(
            name="Players",
            value=str(len(session.players)),
            inline=True,
        )
        embed.set_footer(
            text="Click 'Play a White Card' below to view your hand privately and submit."
        )
        view = RoundActionView(session, channel, self.post_judging)
        await channel.send(embed=embed, view=view)

    async def post_judging(
        self, channel: discord.abc.Messageable, session: GameSession
    ) -> None:
        czar_mention = f"<@{session.card_czar_id}>"
        lines = [
            f"**{idx + 1}.** {card_text}"
            for idx, (_, card_text) in enumerate(session.judging_order)
        ]
        embed = discord.Embed(
            title=f"Round {session.round_number} — Time to Judge!",
            description=(
                f"**Black Card:** {session.black_card}\n\n"
                + "\n".join(lines)
            ),
            color=discord.Color.gold(),
        )
        embed.set_footer(text="Card Czar: select the winning card from the menu below.")
        view = CzarJudgeView(session, channel, self.handle_round_winner)
        await channel.send(
            content=f"{czar_mention}, pick the winning card!",
            embed=embed,
            view=view,
        )

    async def handle_round_winner(
        self,
        channel: discord.abc.Messageable,
        session: GameSession,
        result: RoundResult,
    ) -> None:
        board = "\n".join(
            f"**{name}**: {score} / {session.points_to_win}"
            for name, score in result.scoreboard
        )
        embed = discord.Embed(
            title=f"Round {session.round_number} Winner: {result.winner_name}!",
            description=(
                f"**Black Card:** {result.black_card}\n"
                f"**Winning Card:** {result.winning_white_card}"
            ),
            color=discord.Color.green(),
        )
        embed.add_field(name="Scoreboard", value=board or "—", inline=False)

        if result.game_winner_id is not None:
            embed.title = f"🏆 {result.winner_name} Wins the Game!"
            await channel.send(
                content=f"Congratulations <@{result.winner_id}>!",
                embed=embed,
            )
            return

        await channel.send(embed=embed)
        self._schedule_next_round(channel, session)

    def _schedule_next_round(
        self, channel: discord.abc.Messageable, session: GameSession
    ) -> None:
        existing = self._round_tasks.pop(session.channel_id, None)
        if existing and not existing.done():
            existing.cancel()

        async def _runner() -> None:
            await channel.send(
                f"Next round starts in **{session.timer_seconds}** seconds. "
                "New players can `/join` anytime!"
            )
            await asyncio.sleep(session.timer_seconds)
            if not session.active:
                return
            try:
                session.start_round()
            except GameError as exc:
                await channel.send(str(exc))
                return
            await self.post_round(channel, session)

        self._round_tasks[session.channel_id] = asyncio.create_task(_runner())

    def _register_commands(self) -> None:
        tree = self.tree

        @tree.command(name="cah-help", description="Show CAH bot commands")
        async def cah_help(interaction: discord.Interaction) -> None:
            text = (
                "**Player Commands**\n"
                "• `/join` — Join the game in this channel\n"
                "• `/leave` — Leave the game in this channel\n"
                "• `/hand` — View your current white cards privately\n"
                "• `/status` — Show current game phase, Czar, and scores\n"
                "• `/stats [user]` — View player stats for this server\n"
                "• `/leaderboard` — Top players in this server\n"
                "• `/listpacks` — List available card packs for this server\n\n"
                "**Admin / Host Commands (Manage Server)**\n"
                "• `/start [points_to_win]` — Start the game\n"
                "• `/end` — End the current game\n"
                "• `/resetgame` — Clear lobby & reset game state\n"
                "• `/settimer <seconds>` — Set delay between rounds (5–120s)\n"
                "• `/addcards <pack> <black|white> <text>` — Add a custom card (this server only)\n"
                "• `/removecards <card_id>` — Delete a custom card added in this server\n"
                "• `/filterpacks <pack|all> <enable>` — Enable or disable packs for this server\n"
                "• `/listcards [pack] [type] [limit] [offset]` — Browse cards\n"
                "• `/searchcards <term>` — Search cards by text"
            )
            await interaction.response.send_message(text, ephemeral=True)

        @tree.command(name="join", description="Join the Cards Against Humanity game in this channel")
        async def join_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get_or_create(interaction.guild_id, interaction.channel_id)
            try:
                session.join(interaction.user.id, interaction.user.display_name)
            except GameError as exc:
                await interaction.response.send_message(str(exc), ephemeral=True)
                return
            await interaction.response.send_message(
                f"{interaction.user.mention} joined the game! "
                f"({len(session.players)} player{'s' if len(session.players) != 1 else ''} in lobby)"
            )

        @tree.command(name="leave", description="Leave the game in this channel")
        async def leave_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get(interaction.channel_id)
            if session is None or not session.leave(interaction.user.id):
                await interaction.response.send_message("You are not in a game here.", ephemeral=True)
                return
            await interaction.response.send_message(f"{interaction.user.mention} left the game.")

        @tree.command(name="hand", description="View your current white cards privately")
        async def hand_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get(interaction.channel_id)
            if session is None or interaction.user.id not in session.players:
                await interaction.response.send_message("You are not in a game in this channel.", ephemeral=True)
                return
            hand = session.players[interaction.user.id].hand
            if not hand:
                await interaction.response.send_message(
                    "Cards will be dealt when `/start` is run.", ephemeral=True
                )
                return
            lines = "\n".join(f"**{i + 1}.** {card}" for i, card in enumerate(hand))
            await interaction.response.send_message(f"**Your Hand:**\n{lines}", ephemeral=True)

        @tree.command(name="status", description="Show current game status and scores")
        async def status_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get(interaction.channel_id)
            if session is None or not session.players:
                await interaction.response.send_message(
                    "No game in this channel yet. Use `/join` to start a lobby!", ephemeral=True
                )
                return
            board = "\n".join(
                f"• **{name}**: {score}" for name, score in session.scoreboard()
            )
            czar = f"<@{session.card_czar_id}>" if session.card_czar_id else "None"
            await interaction.response.send_message(
                f"**Phase:** `{session.phase}` | **Round:** {session.round_number} | **Czar:** {czar}\n"
                f"**Target score:** {session.points_to_win}\n"
                f"**Players:**\n{board}",
                ephemeral=True,
            )

        @tree.command(name="start", description="Start the Cards Against Humanity game")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def start_cmd(
            interaction: discord.Interaction,
            points_to_win: app_commands.Range[int, 1, 50] | None = None,
        ) -> None:
            if interaction.guild_id is None or interaction.channel_id is None or interaction.channel is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get_or_create(interaction.guild_id, interaction.channel_id)
            try:
                session.start_game(points_to_win=points_to_win)
            except GameError as exc:
                await interaction.response.send_message(str(exc), ephemeral=True)
                return
            await interaction.response.send_message(
                f"Game started! First to **{session.points_to_win}** points wins."
            )
            await self.post_round(interaction.channel, session)

        @tree.command(name="end", description="End the current game in this channel")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def end_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            task = self._round_tasks.pop(interaction.channel_id, None)
            if task and not task.done():
                task.cancel()
            session = self.games.get(interaction.channel_id)
            if session is None or not session.active:
                await interaction.response.send_message("No active game to end.", ephemeral=True)
                return
            session.end_game(record_stats=True)
            await interaction.response.send_message("Game ended. Lobby players kept for the next game.")

        @tree.command(name="resetgame", description="Reset the game and clear the lobby")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def reset_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            task = self._round_tasks.pop(interaction.channel_id, None)
            if task and not task.done():
                task.cancel()
            session = self.games.get(interaction.channel_id)
            if session is not None:
                session.reset()
            await interaction.response.send_message("Game and lobby reset.", ephemeral=True)

        @tree.command(name="settimer", description="Set the delay between rounds (5–120 seconds)")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def settimer_cmd(
            interaction: discord.Interaction,
            seconds: app_commands.Range[int, 5, 120],
        ) -> None:
            if interaction.guild_id is None or interaction.channel_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            session = self.games.get_or_create(interaction.guild_id, interaction.channel_id)
            session.timer_seconds = seconds
            await interaction.response.send_message(
                f"Between-rounds timer set to **{seconds}** seconds.", ephemeral=True
            )

        @tree.command(name="stats", description="View player statistics for this server")
        async def stats_cmd(
            interaction: discord.Interaction,
            user: discord.Member | None = None,
        ) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            target = user or interaction.user
            stats = self.db.get_player_stats(interaction.guild_id, player_id=target.id)
            if stats is None:
                await interaction.response.send_message(
                    f"No stats recorded yet for **{target.display_name}** in this server.",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                f"**Stats for {stats.username}** (this server)\n"
                f"• Round wins: **{stats.round_wins}**\n"
                f"• Game wins: **{stats.game_wins}**\n"
                f"• Games played: **{stats.games_played}**",
                ephemeral=True,
            )

        @tree.command(name="leaderboard", description="Show top CAH players in this server")
        async def leaderboard_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            leaders = self.db.get_leaderboard(interaction.guild_id, limit=10)
            if not leaders:
                await interaction.response.send_message(
                    "No games recorded yet in this server.", ephemeral=True
                )
                return
            lines = [
                f"**{i + 1}. {p.username}** — {p.game_wins} game wins, {p.round_wins} round wins ({p.games_played} played)"
                for i, p in enumerate(leaders)
            ]
            await interaction.response.send_message("**Server Leaderboard**\n" + "\n".join(lines))

        @tree.command(name="listpacks", description="List available card packs for this server")
        async def listpacks_cmd(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            packs = self.db.list_packs(interaction.guild_id)
            if not packs:
                await interaction.response.send_message("No card packs found.", ephemeral=True)
                return
            lines = [
                f"• **{p['pack_name']}** ({'enabled' if p['enabled'] else 'disabled'}"
                f"{', custom' if p['has_custom'] else ''}) — "
                f"{p['black_count']} black, {p['white_count']} white"
                for p in packs
            ]
            await interaction.response.send_message("\n".join(lines), ephemeral=True)

        @tree.command(name="filterpacks", description="Enable or disable a card pack (or 'all') for this server")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def filterpacks_cmd(
            interaction: discord.Interaction,
            pack_name: str,
            enable: bool,
        ) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            updated = self.db.set_pack_enabled(interaction.guild_id, pack_name, enable)
            if updated == 0:
                await interaction.response.send_message(
                    f"No pack named `{pack_name}` found in this server. Run `/listpacks` to see pack names.",
                    ephemeral=True,
                )
                return
            verb = "enabled" if enable else "disabled"
            await interaction.response.send_message(
                f"Pack `{pack_name}` {verb} for this server ({updated} pack{'s' if updated != 1 else ''} updated).",
                ephemeral=True,
            )

        @tree.command(name="addcards", description="Add a custom black or white card to this server")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.choices(
            card_type=[
                app_commands.Choice(name="black", value="black"),
                app_commands.Choice(name="white", value="white"),
            ]
        )
        async def addcards_cmd(
            interaction: discord.Interaction,
            pack_name: str,
            card_type: app_commands.Choice[str],
            card_text: str,
        ) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            try:
                rec = self.db.add_card(
                    interaction.guild_id, pack_name, card_type.value, card_text
                )
            except (ValueError, sqlite3.IntegrityError) as exc:
                await interaction.response.send_message(f"Could not add card: {exc}", ephemeral=True)
                return
            await interaction.response.send_message(
                f"Added {rec.card_type} card **#{rec.card_id}** to **{rec.pack_name}** (this server): {rec.card_text}",
                ephemeral=True,
            )

        @tree.command(name="removecards", description="Remove a custom card added in this server")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def removecards_cmd(interaction: discord.Interaction, card_id: int) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            removed = self.db.remove_card(interaction.guild_id, card_id)
            if removed is None:
                await interaction.response.send_message(
                    f"Custom card #{card_id} not found in this server. "
                    "(Built-in starter cards can be disabled with `/filterpacks`, not deleted.)",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                f"Removed custom card **#{removed.card_id}** ({removed.pack_name} / {removed.card_type}): {removed.card_text}",
                ephemeral=True,
            )

        @tree.command(name="listcards", description="List cards available in this server")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.choices(
            card_type=[
                app_commands.Choice(name="black", value="black"),
                app_commands.Choice(name="white", value="white"),
            ]
        )
        async def listcards_cmd(
            interaction: discord.Interaction,
            pack_name: str | None = None,
            card_type: app_commands.Choice[str] | None = None,
            limit: app_commands.Range[int, 1, 25] = 15,
            offset: app_commands.Range[int, 0, 10000] = 0,
        ) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            cards = self.db.list_cards(
                interaction.guild_id,
                pack_name=pack_name,
                card_type=card_type.value if card_type else None,
                limit=limit,
                offset=offset,
            )
            if not cards:
                await interaction.response.send_message("No matching cards found.", ephemeral=True)
                return
            lines = [
                f"`#{c.card_id}` [{c.pack_name} · {c.card_type}{' · custom' if c.guild_id else ''}] {c.card_text}"
                for c in cards
            ]
            body = "\n".join(lines)[:1950]
            await interaction.response.send_message(body, ephemeral=True)

        @tree.command(name="searchcards", description="Search cards available in this server")
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def searchcards_cmd(interaction: discord.Interaction, search_term: str) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message("Run this in a server channel.", ephemeral=True)
                return
            matches = self.db.search_cards(interaction.guild_id, search_term, limit=15)
            if not matches:
                await interaction.response.send_message("No cards matched your search.", ephemeral=True)
                return
            lines = [
                f"`#{c.card_id}` ({score}%) [{c.pack_name} · {c.card_type}{' · custom' if c.guild_id else ''}] {c.card_text}"
                for score, c in matches
            ]
            body = "\n".join(lines)[:1950]
            await interaction.response.send_message(body, ephemeral=True)

        @tree.error
        async def on_app_command_error(
            interaction: discord.Interaction, error: app_commands.AppCommandError
        ) -> None:
            if isinstance(error, app_commands.MissingPermissions):
                msg = "You need the **Manage Server** permission to use this command."
            else:
                logger.exception("Unhandled slash command error: %s", error)
                msg = f"Command failed: {error}"
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


def main() -> None:
    settings = load_settings()
    _configure_logging(settings.log_level)
    if not settings.discord_token or settings.discord_token == "paste-bot-token-here":
        logger.error(
            "DISCORD_TOKEN is not configured. Set DISCORD_TOKEN in your .env file and restart."
        )
        sys.exit(1)

    db = CardDatabase(settings.db_path)
    bot = CAHBot(settings=settings, db=db)
    try:
        bot.run(settings.discord_token, log_handler=None)
    finally:
        db.close()
