"""Discord 게임 진행 화면 Embed, 공격 대상 Select, 추측 Modal, 기권 확인 View 모듈."""

from __future__ import annotations

import discord
from discord.utils import escape_markdown

from baseball.controller.game_controller import (
    ControllerStage,
    GameController,
    GameSnapshot,
    PlayerInfo,
)
from baseball.model.enums import GameMode
from baseball.model.exceptions import InvalidInputException
from baseball.model.rules import GameRules

_MAX_LOG_FIELD_LENGTH: int = 1000
_MAX_MODAL_TITLE_LENGTH: int = 45


def _format_logs_field(logs: tuple[str, ...]) -> str:
    """Discord Embed 필드 제한(1024자)에 맞춰 최근 게임 기록을 코드 블록으로 변환한다."""
    if not logs:
        return "아직 진행 기록이 없다."

    selected: list[str] = []
    current_len = 0
    for line in reversed(logs):
        addition = len(line) + (1 if selected else 0)
        if current_len + addition > _MAX_LOG_FIELD_LENGTH - 12:
            if not selected:
                selected.append(line[: _MAX_LOG_FIELD_LENGTH - 15] + "...")
            break
        selected.append(line)
        current_len += addition

    selected.reverse()
    # 기록은 코드 블록 안에 표시하므로, 블록을 끊는 백틱만 작은따옴표로 바꾼다.
    body = "\n".join(selected).replace("`", "'")
    return f"```text\n{body}\n```"


def _join_names(players: tuple[PlayerInfo, ...]) -> str:
    """참가자 이름을 Embed 서식이 깨지지 않게 처리해 쉼표로 이어 붙인다."""
    return ", ".join(escape_markdown(player.name) for player in players)


def _format_turn_order(snapshot: GameSnapshot) -> str:
    """확정된 턴 순서를 현재 턴·탈락 표시와 함께 문자열로 반환한다."""
    if not snapshot.turn_order:
        return "-"

    current_id = snapshot.current_player.user_id if snapshot.current_player else None
    parts: list[str] = []
    for player in snapshot.turn_order:
        name = escape_markdown(player.name)
        if not player.alive:
            parts.append(f"~~{name}~~")
        elif player.user_id == current_id:
            parts.append(f"**[{name}]**")
        else:
            parts.append(name)
    return " → ".join(parts)


def _build_playing_embed(snapshot: GameSnapshot) -> discord.Embed:
    """PLAYING 단계의 게임 현황 Embed를 생성한다."""
    mode = snapshot.mode
    embed = discord.Embed(
        title=f"⚾ {mode.display_name} — 진행 중",
        color=discord.Color.gold(),
    )

    current = snapshot.current_player
    if current is not None:
        turn_text = f"**{escape_markdown(current.name)}**님 차례"
    else:
        turn_text = "대기 중"
    embed.add_field(name="현재 턴", value=turn_text, inline=True)

    if snapshot.deadline_unix is not None:
        time_text = (
            f"<t:{snapshot.deadline_unix}:R> "
            f"(턴당 {GameRules.TURN_SECONDS}초)"
        )
    else:
        time_text = f"턴당 {GameRules.TURN_SECONDS}초"
    embed.add_field(name="남은 시간", value=time_text, inline=True)

    if mode is GameMode.PVE:
        remaining = (
            snapshot.remaining_attempts
            if snapshot.remaining_attempts is not None
            else GameRules.PVE_MAX_ATTEMPTS
        )
        status_text = f"남은 시도: **{remaining}/{GameRules.PVE_MAX_ATTEMPTS}**"
    elif mode is GameMode.MULTI:
        alive_text = _join_names(snapshot.alive_players) or "없음"
        eliminated_text = _join_names(snapshot.eliminated_players) or "없음"
        status_text = f"생존: {alive_text} / 탈락: {eliminated_text}"
    else:
        status_text = f"대결: {_join_names(snapshot.players)}"
    embed.add_field(name="상태", value=status_text, inline=False)

    if mode is not GameMode.PVE and snapshot.turn_order:
        embed.add_field(
            name="턴 순서",
            value=_format_turn_order(snapshot),
            inline=False,
        )

    embed.add_field(
        name="게임 기록",
        value=_format_logs_field(snapshot.logs),
        inline=False,
    )
    embed.set_footer(text=snapshot.event_message)
    return embed


def _build_finished_embed(snapshot: GameSnapshot) -> discord.Embed:
    """FINISHED 단계의 게임 결과 Embed를 생성한다."""
    mode = snapshot.mode
    winner = snapshot.winner

    if winner is not None:
        winner_name = escape_markdown(winner.name)
        title = (
            f"🏆 {mode.display_name} — {winner_name}님 우승!"
            if mode is GameMode.MULTI
            else f"🏆 {mode.display_name} — {winner_name}님 승리!"
        )
        description = f"**{winner_name}**님이 최종 승리했다."
        color = discord.Color.green()
    else:
        title = f"💥 {mode.display_name} — 실패"
        answer_text = f"정답은 **{snapshot.answer}**이다." if snapshot.answer else ""
        description = f"아쉽게도 실패했다. {answer_text}".strip()
        color = discord.Color.red()

    embed = discord.Embed(title=title, description=description, color=color)

    if snapshot.stats_save_error:
        embed.add_field(
            name="전적 저장 경고",
            value=f"⚠️ {escape_markdown(snapshot.stats_save_error)}",
            inline=False,
        )
    else:
        embed.add_field(
            name="전적 안내",
            value="전적이 `stats.csv`에 저장되었다. `/전적` 명령어로 확인할 수 있다.",
            inline=False,
        )

    embed.add_field(
        name="게임 기록",
        value=_format_logs_field(snapshot.logs),
        inline=False,
    )
    embed.set_footer(text=snapshot.event_message)
    return embed


def _build_aborted_embed(snapshot: GameSnapshot) -> discord.Embed:
    """ABORTED 단계의 무효 종료 안내 Embed를 생성한다."""
    embed = discord.Embed(
        title=f"🚫 {snapshot.mode.display_name} — 무효 종료",
        description=(
            f"{escape_markdown(snapshot.event_message)}\n"
            "무효 처리된 게임은 전적에 기록되지 않는다."
        ),
        color=discord.Color.light_grey(),
    )
    if snapshot.logs:
        embed.add_field(
            name="마지막 기록",
            value=_format_logs_field(snapshot.logs),
            inline=False,
        )
    embed.set_footer(text="새 게임을 시작하려면 /숫자야구 명령어를 사용한다.")
    return embed


def build_game_embed(snapshot: GameSnapshot) -> discord.Embed:
    """진행 단계(PLAYING/FINISHED/ABORTED)에 맞는 게임 Embed를 반환한다."""
    if snapshot.stage is ControllerStage.PLAYING:
        return _build_playing_embed(snapshot)
    if snapshot.stage is ControllerStage.FINISHED:
        return _build_finished_embed(snapshot)
    if snapshot.stage is ControllerStage.ABORTED:
        return _build_aborted_embed(snapshot)
    return _build_playing_embed(snapshot)


class GuessInputModal(discord.ui.Modal):
    """현재 턴 참가자의 3자리 추측 숫자를 입력받는 Discord Modal."""

    def __init__(
        self,
        controller: GameController,
        *,
        target_user_id: int | None = None,
        target_name: str | None = None,
    ) -> None:
        raw_title = (
            f"추측 숫자 입력 ({target_name} 대상)"
            if target_name
            else "추측 숫자 입력"
        )
        super().__init__(
            title=raw_title[:_MAX_MODAL_TITLE_LENGTH],
            timeout=GameRules.TURN_SECONDS,
        )
        self._controller = controller
        self._target_user_id = target_user_id
        self._target_name = target_name

        self.guess_input: discord.ui.TextInput[GuessInputModal] = discord.ui.TextInput(
            label=(
                f"추측 숫자 ({GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT}, "
                f"중복 없는 {GameRules.DIGITS}자리)"
            ),
            placeholder="예: 472",
            min_length=GameRules.DIGITS,
            max_length=GameRules.DIGITS,
            required=True,
        )
        self.add_item(self.guess_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        """추측 숫자를 검증·판정하고 본인에게 판정 결과를 안내한다."""
        raw_value = self.guess_input.value.strip()
        try:
            result, snap = await self._controller.submit_guess(
                interaction.user.id,
                raw_value,
                target_user_id=self._target_user_id,
            )
        except (InvalidInputException, PermissionError, ValueError, RuntimeError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        target_prefix = (
            f"[{escape_markdown(self._target_name)}] " if self._target_name else ""
        )
        message = f"🎯 {target_prefix}**{raw_value}** → **{result}**"
        if snap.stage is ControllerStage.FINISHED:
            if snap.winner is not None and snap.winner.user_id == interaction.user.id:
                message += " (정답! 승리했다.)"
            elif snap.remaining_attempts == 0:
                message += f" (시도 횟수 소진. 정답: {snap.answer})"
        elif snap.remaining_attempts is not None:
            message += f" (남은 횟수 {snap.remaining_attempts}/{GameRules.PVE_MAX_ATTEMPTS})"

        await interaction.response.send_message(message, ephemeral=True)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ) -> None:
        """예기치 않은 추측 입력 오류를 본인에게만 안내한다."""
        message = f"⚠️ 추측 처리 중 오류가 발생했다: {error}"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class GiveUpConfirmView(discord.ui.View):
    """기권 버튼 클릭 시 본인에게만 표시되는 최종 확인 View."""

    def __init__(
        self,
        controller: GameController,
        requester_id: int,
        *,
        timeout: float | None = 30,
    ) -> None:
        super().__init__(timeout=timeout)
        self._controller = controller
        self._requester_id = requester_id

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    @discord.ui.button(label="기권 확인", style=discord.ButtonStyle.danger, emoji="🏳️")
    async def confirm_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[GiveUpConfirmView],
    ) -> None:
        """현재 턴 소유자를 재확인한 뒤 기권 처리한다."""
        if interaction.user.id != self._requester_id:
            await interaction.response.send_message(
                "⚠️ 본인의 기권 확인 창만 조작할 수 있다.",
                ephemeral=True,
            )
            return

        try:
            await self._controller.give_up(interaction.user.id)
        except (PermissionError, RuntimeError) as exc:
            self._disable_all()
            self.stop()
            await interaction.response.edit_message(content=f"⚠️ {exc}", view=self)
            return

        self._disable_all()
        self.stop()
        await interaction.response.edit_message(
            content="기권 처리되었다.",
            view=self,
        )

    @discord.ui.button(label="계속 진행", style=discord.ButtonStyle.secondary)
    async def cancel_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[GiveUpConfirmView],
    ) -> None:
        """기권을 취소하고 현재 턴을 계속 진행한다."""
        if interaction.user.id != self._requester_id:
            await interaction.response.send_message(
                "⚠️ 본인의 기권 확인 창만 조작할 수 있다.",
                ephemeral=True,
            )
            return

        self._disable_all()
        self.stop()
        await interaction.response.edit_message(
            content="기권을 취소했다. 제한 시간 안에 추측을 입력한다.",
            view=self,
        )


class TargetSelect(discord.ui.Select["GameView"]):
    """다인 PvP 모드에서 공격할 생존 상대를 지목하는 드롭다운 컴포넌트."""

    def __init__(
        self,
        targets: tuple[PlayerInfo, ...],
        *,
        disabled: bool,
        preselected_id: int | None = None,
    ) -> None:
        if targets:
            options = [
                discord.SelectOption(
                    label=target.name,
                    value=str(target.user_id),
                    description="생존 참가자",
                    default=(preselected_id is not None and target.user_id == preselected_id),
                )
                for target in targets
            ]
        else:
            options = [
                discord.SelectOption(
                    label="지목 가능한 상대 없음",
                    value="none",
                    description="현재 선택할 수 있는 대상이 없다.",
                )
            ]

        super().__init__(
            placeholder="공격할 상대를 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            disabled=disabled or not targets,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        """현재 턴 유저의 선택 결과를 GameView에 저장한다."""
        view = self.view
        if view is None:
            return

        snap = view.controller.snapshot
        current = snap.current_player
        if snap.stage is not ControllerStage.PLAYING or current is None:
            await interaction.response.send_message(
                "⚠️ 현재 진행 중인 게임이 아니다.",
                ephemeral=True,
            )
            return

        if interaction.user.id != current.user_id:
            await interaction.response.send_message(
                f"⚠️ 현재 **{escape_markdown(current.name)}**님의 턴이다. "
                "본인 턴에만 상대를 지목할 수 있다.",
                ephemeral=True,
            )
            return

        raw_value = self.values[0]
        if raw_value == "none":
            await interaction.response.send_message(
                "⚠️ 선택할 수 있는 공격 대상이 없다.",
                ephemeral=True,
            )
            return

        target_id = int(raw_value)
        target = next((t for t in snap.valid_targets if t.user_id == target_id), None)
        if target is None:
            await interaction.response.send_message(
                "⚠️ 유효하지 않은 공격 대상이다.",
                ephemeral=True,
            )
            return

        view.set_selected_target(target.user_id)
        await interaction.response.send_message(
            f"🎯 공격 대상으로 **{escape_markdown(target.name)}**님을 선택했다. "
            "이제 **추측 입력** 버튼을 누른다.",
            ephemeral=True,
        )


class GameView(discord.ui.View):
    """PLAYING 단계의 공격 대상 지목, 추측 입력 모달 호출, 기권 확인을 제공하는 View."""

    def __init__(
        self,
        controller: GameController,
        *,
        timeout: float | None = None,
    ) -> None:
        super().__init__(timeout=timeout)
        self._controller = controller
        snap = controller.snapshot
        is_turn_active = (
            snap.stage is ControllerStage.PLAYING and snap.current_player is not None
        )

        self._selected_target_id: int | None = None
        if snap.mode is GameMode.MULTI:
            if len(snap.valid_targets) == 1:
                self._selected_target_id = snap.valid_targets[0].user_id
            self.add_item(
                TargetSelect(
                    snap.valid_targets,
                    disabled=not is_turn_active,
                    preselected_id=self._selected_target_id,
                )
            )
            button_row = 1
        else:
            button_row = 0

        self.guess_button: discord.ui.Button[GameView] = discord.ui.Button(
            label="추측 입력",
            style=discord.ButtonStyle.primary,
            emoji="🎯",
            disabled=not is_turn_active,
            row=button_row,
        )
        self.guess_button.callback = self._on_guess_clicked
        self.add_item(self.guess_button)

        self.give_up_button: discord.ui.Button[GameView] = discord.ui.Button(
            label="기권",
            style=discord.ButtonStyle.danger,
            emoji="🏳️",
            disabled=not is_turn_active,
            row=button_row,
        )
        self.give_up_button.callback = self._on_give_up_clicked
        self.add_item(self.give_up_button)

    @property
    def controller(self) -> GameController:
        """연결된 게임 컨트롤러를 반환한다."""
        return self._controller

    def set_selected_target(self, target_user_id: int) -> None:
        """다인 PvP 모드에서 현재 턴에 선택된 공격 대상 ID를 기록한다."""
        self._selected_target_id = target_user_id

    async def _on_guess_clicked(self, interaction: discord.Interaction) -> None:
        """현재 턴 소유자와 공격 대상을 확인한 뒤 추측 입력 모달을 연다."""
        snap = self._controller.snapshot
        current = snap.current_player
        if snap.stage is not ControllerStage.PLAYING or current is None:
            await interaction.response.send_message(
                "⚠️ 진행 중인 게임이 아니다.",
                ephemeral=True,
            )
            return

        if interaction.user.id != current.user_id:
            await interaction.response.send_message(
                f"⚠️ 현재 **{escape_markdown(current.name)}**님의 턴이다.",
                ephemeral=True,
            )
            return

        target_id: int | None = None
        target_name: str | None = None

        if snap.mode is GameMode.MULTI:
            if self._selected_target_id is None and len(snap.valid_targets) == 1:
                self._selected_target_id = snap.valid_targets[0].user_id

            target = next(
                (t for t in snap.valid_targets if t.user_id == self._selected_target_id),
                None,
            )
            if target is None:
                await interaction.response.send_message(
                    "⚠️ 먼저 위 드롭다운에서 공격할 상대를 선택해야 한다.",
                    ephemeral=True,
                )
                return
            target_id = target.user_id
            target_name = target.name
        elif snap.valid_targets:
            target_name = snap.valid_targets[0].name

        await interaction.response.send_modal(
            GuessInputModal(
                self._controller,
                target_user_id=target_id,
                target_name=target_name,
            )
        )

    async def _on_give_up_clicked(self, interaction: discord.Interaction) -> None:
        """현재 턴 소유자에게만 기권 최종 확인 창을 표시한다."""
        snap = self._controller.snapshot
        current = snap.current_player
        if snap.stage is not ControllerStage.PLAYING or current is None:
            await interaction.response.send_message(
                "⚠️ 진행 중인 게임이 아니다.",
                ephemeral=True,
            )
            return

        if interaction.user.id != current.user_id:
            await interaction.response.send_message(
                f"⚠️ 현재 **{escape_markdown(current.name)}**님의 턴일 때만 기권할 수 있다.",
                ephemeral=True,
            )
            return

        confirm_view = GiveUpConfirmView(self._controller, interaction.user.id)
        await interaction.response.send_message(
            "정말 기권하겠는가? 기권 시 되돌릴 수 없다.",
            view=confirm_view,
            ephemeral=True,
        )
