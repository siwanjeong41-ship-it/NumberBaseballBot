"""Discord 로비 모집 화면 Embed 및 버튼 View 모듈."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import discord

from baseball.controller.game_controller import ControllerStage, GameController, GameSnapshot
from baseball.model.enums import GameMode
from baseball.model.exceptions import InvalidInputException
from baseball.view.secret_modal import SecretSetupView, build_setup_embed

SnapshotHandler = Callable[[GameSnapshot], Awaitable[None]]


def build_lobby_embed(snapshot: GameSnapshot) -> discord.Embed:
    """현재 로비 상태와 참가자 목록을 표시하는 Embed를 생성한다."""
    mode = snapshot.mode
    embed = discord.Embed(
        title=f"🎮 숫자야구 로비 — {mode.display_name}",
        description=(
            f"필요 인원: **{mode.min_players}~{mode.max_players}명** "
            f"(현재 **{len(snapshot.players)}명**)"
        ),
        color=discord.Color.green(),
    )

    lines: list[str] = []
    for index, player in enumerate(snapshot.players, start=1):
        badges: list[str] = []
        if player.user_id == snapshot.host_id:
            badges.append("방장")
        if player.is_computer:
            badges.append("AI")
        badge_text = f" ({', '.join(badges)})" if badges else ""
        lines.append(f"{index}. **{player.name}**{badge_text}")

    embed.add_field(name="참가자 목록", value="\n".join(lines) or "없음", inline=False)
    embed.set_footer(text=snapshot.event_message)
    return embed


class LobbyView(discord.ui.View):
    """게임 로비 참가, AI 추가, 나가기, 시작, 취소를 처리하는 Discord View."""

    def __init__(
        self,
        controller: GameController,
        *,
        on_state_updated: SnapshotHandler | None = None,
        on_game_started: SnapshotHandler | None = None,
        timeout: float | None = 300,
    ) -> None:
        super().__init__(timeout=timeout)
        self._controller = controller
        self._on_state_updated = on_state_updated
        self._on_game_started = on_game_started
        self._sync_button_states()

    def _sync_button_states(self) -> None:
        snap = self._controller.snapshot
        is_lobby = snap.stage is ControllerStage.LOBBY
        is_pve = snap.mode is GameMode.PVE
        is_full = len(snap.players) >= snap.mode.max_players

        self.join_button.disabled = (not is_lobby) or is_pve or is_full
        self.add_ai_button.disabled = (not is_lobby) or is_pve or is_full
        self.leave_button.disabled = not is_lobby
        self.start_button.disabled = not self._controller.can_start_lobby()
        self.cancel_button.disabled = not is_lobby

    async def _refresh_message(
        self,
        interaction: discord.Interaction,
        snap: GameSnapshot,
    ) -> None:
        self._sync_button_states()
        if snap.stage is ControllerStage.LOBBY:
            await interaction.response.edit_message(embed=build_lobby_embed(snap), view=self)
        elif snap.stage is ControllerStage.SETUP:
            self.stop()
            setup_view = SecretSetupView(
                self._controller,
                on_state_updated=self._on_state_updated,
            )
            await interaction.response.edit_message(embed=build_setup_embed(snap), view=setup_view)
        elif snap.stage is ControllerStage.ABORTED:
            self.stop()
            embed = discord.Embed(
                title="🚫 로비 취소됨",
                description=snap.event_message,
                color=discord.Color.light_grey(),
            )
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            self.stop()
            await interaction.response.edit_message(embed=build_lobby_embed(snap), view=None)

        if self._on_state_updated is not None:
            await self._on_state_updated(snap)

    @discord.ui.button(label="참가", style=discord.ButtonStyle.success, emoji="🙋")
    async def join_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[LobbyView],
    ) -> None:
        """현재 유저를 로비에 추가한다."""
        try:
            snap = await self._controller.join_lobby(
                interaction.user.id,
                interaction.user.display_name,
            )
        except (ValueError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return
        await self._refresh_message(interaction, snap)

    @discord.ui.button(label="AI 추가", style=discord.ButtonStyle.secondary, emoji="🤖")
    async def add_ai_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[LobbyView],
    ) -> None:
        """단독 시연용 테스트 AI 참가자를 로비에 추가한다(방장 전용)."""
        try:
            snap = await self._controller.add_bot_player(interaction.user.id)
        except (PermissionError, ValueError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return
        await self._refresh_message(interaction, snap)

    @discord.ui.button(label="나가기", style=discord.ButtonStyle.secondary, emoji="🚪")
    async def leave_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[LobbyView],
    ) -> None:
        """로비에서 퇴장한다. 방장이 퇴장하면 로비가 취소된다."""
        try:
            snap = await self._controller.leave_lobby(interaction.user.id)
        except (ValueError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return
        await self._refresh_message(interaction, snap)

    @discord.ui.button(label="게임 시작", style=discord.ButtonStyle.primary, emoji="▶️")
    async def start_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[LobbyView],
    ) -> None:
        """인원 조건을 확인한 뒤 게임을 시작한다(방장 전용)."""
        try:
            snap = await self._controller.start_game(interaction.user.id)
        except (InvalidInputException, PermissionError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        if snap.stage is ControllerStage.PLAYING and self._on_game_started is not None:
            self.stop()
            await interaction.response.defer()
            await self._on_game_started(snap)
            return

        await self._refresh_message(interaction, snap)

    @discord.ui.button(label="로비 취소", style=discord.ButtonStyle.danger, emoji="✖️")
    async def cancel_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[LobbyView],
    ) -> None:
        """로비를 취소하고 무효 처리한다(방장 전용)."""
        try:
            snap = await self._controller.cancel_game(
                interaction.user.id,
                reason="방장이 로비를 취소했다.",
            )
        except PermissionError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return
        await self._refresh_message(interaction, snap)

    async def on_timeout(self) -> None:
        """제한 시간 동안 조작이 없으면 로비를 무효 처리하여 채널 점유를 해제한다."""
        if self._controller.stage is not ControllerStage.LOBBY:
            return
        try:
            await self._controller.cancel_game(
                reason="로비가 장시간 조작되지 않아 자동으로 무효 처리되었다."
            )
        except (PermissionError, RuntimeError):
            return
