"""비밀 숫자 은닉 입력을 위한 Discord Modal 및 버튼 View 모듈."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import discord
from discord.utils import escape_markdown

from baseball.controller.game_controller import ControllerStage, GameController, GameSnapshot
from baseball.model.exceptions import InvalidInputException
from baseball.model.rules import GameRules

SnapshotHandler = Callable[[GameSnapshot], Awaitable[None]]


def build_setup_embed(snapshot: GameSnapshot) -> discord.Embed:
    """비밀 숫자 설정 단계의 현재 상태를 요약하는 Embed를 생성한다."""
    embed = discord.Embed(
        title=f"⚾ {snapshot.mode.display_name} — 비밀 숫자 설정",
        description=(
            "모든 참가자는 아래 **비밀 숫자 입력** 버튼을 눌러 "
            f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 사이의 중복 없는 "
            f"{GameRules.DIGITS}자리 숫자를 설정한다.\n"
            "입력창은 본인에게만 보이므로 다른 참가자에게 노출되지 않는다."
        ),
        color=discord.Color.blue(),
    )

    lines: list[str] = []
    for player in snapshot.players:
        status = "✅ 설정 완료" if player.has_secret else "⏳ 대기 중"
        lines.append(f"• **{escape_markdown(player.name)}** — {status}")

    embed.add_field(name="설정 현황", value="\n".join(lines) or "참가자 없음", inline=False)
    embed.set_footer(text=snapshot.event_message)
    return embed


class SecretInputModal(discord.ui.Modal):
    """참가자 본인의 비밀 숫자를 비공개로 입력받는 Discord Modal."""

    def __init__(
        self,
        controller: GameController,
        *,
        on_state_updated: SnapshotHandler | None = None,
    ) -> None:
        super().__init__(title="비밀 숫자 설정", timeout=180)
        self._controller = controller
        self._on_state_updated = on_state_updated

        self.secret_input: discord.ui.TextInput[SecretInputModal] = discord.ui.TextInput(
            label=f"비밀 숫자 ({GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT}, 중복 없는 {GameRules.DIGITS}자리)",
            placeholder="예: 472",
            min_length=GameRules.DIGITS,
            max_length=GameRules.DIGITS,
            required=True,
        )
        self.add_item(self.secret_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        """입력값을 검증하여 컨트롤러에 등록하고 본인에게만 결과를 안내한다."""
        raw_value = self.secret_input.value.strip()
        try:
            snap = await self._controller.submit_secret(interaction.user.id, raw_value)
        except (InvalidInputException, PermissionError, ValueError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        if snap.stage is ControllerStage.PLAYING:
            await interaction.response.send_message(
                "✅ 비밀 숫자 설정을 완료했다. 모든 참가자가 준비되어 게임을 시작한다.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "✅ 비밀 숫자가 저장되었다. 다른 참가자의 입력을 기다린다.",
                ephemeral=True,
            )

        if self._on_state_updated is not None:
            await self._on_state_updated(snap)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ) -> None:
        """예기치 않은 모달 처리 오류를 본인에게만 안내한다."""
        message = f"⚠️ 입력 처리 중 오류가 발생했다: {error}"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class SecretSetupView(discord.ui.View):
    """SETUP 단계에서 비밀 숫자 입력 및 설정 취소를 제공하는 Discord View."""

    def __init__(
        self,
        controller: GameController,
        *,
        on_state_updated: SnapshotHandler | None = None,
        timeout: float | None = 300,
    ) -> None:
        super().__init__(timeout=timeout)
        self._controller = controller
        self._on_state_updated = on_state_updated
        self._initial_ready_ids = controller.snapshot.secret_ready_ids

    @discord.ui.button(
        label="비밀 숫자 입력",
        style=discord.ButtonStyle.primary,
        emoji="🔒",
    )
    async def open_secret_modal(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[SecretSetupView],
    ) -> None:
        """참가자 본인의 비밀 숫자 입력 모달을 연다."""
        snap = self._controller.snapshot
        if snap.stage is not ControllerStage.SETUP:
            await interaction.response.send_message(
                "비밀 숫자 설정 단계가 이미 종료되었다.",
                ephemeral=True,
            )
            return

        participant_ids = {p.user_id for p in snap.players}
        if interaction.user.id not in participant_ids:
            await interaction.response.send_message(
                "현재 게임 참가자만 비밀 숫자를 입력할 수 있다.",
                ephemeral=True,
            )
            return

        if interaction.user.id in snap.secret_ready_ids:
            await interaction.response.send_message(
                "이미 비밀 숫자를 설정했다.",
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(
            SecretInputModal(self._controller, on_state_updated=self._on_state_updated)
        )

    @discord.ui.button(
        label="설정 취소",
        style=discord.ButtonStyle.danger,
        emoji="✖️",
    )
    async def cancel_setup(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[SecretSetupView],
    ) -> None:
        """참가자 또는 방장이 비밀 숫자 설정 단계를 취소해 무효 처리한다."""
        try:
            snap = await self._controller.cancel_game(
                interaction.user.id,
                reason=f"{interaction.user.display_name}님이 비밀 숫자 설정을 취소하여 무효 처리되었다.",
            )
        except PermissionError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        self.stop()
        await interaction.response.send_message("게임을 취소하고 무효 처리했다.", ephemeral=True)
        if self._on_state_updated is not None:
            await self._on_state_updated(snap)

    async def on_timeout(self) -> None:
        """설정 진행 없이 제한 시간이 지나면 게임을 무효 처리하여 채널 점유를 해제한다."""
        snap = self._controller.snapshot
        if snap.stage is not ControllerStage.SETUP:
            return
        if snap.secret_ready_ids != self._initial_ready_ids:
            return
        try:
            await self._controller.cancel_game(
                reason="비밀 숫자 설정이 장시간 진행되지 않아 자동으로 무효 처리되었다."
            )
        except (PermissionError, RuntimeError):
            return
