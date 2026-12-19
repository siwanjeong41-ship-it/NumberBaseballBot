"""Discord 슬래시 커맨드 등록, 채널 메시지 동기화 및 봇 실행 모듈."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import discord
from discord import app_commands

from baseball.controller.game_controller import (
    ControllerStage,
    GameController,
    GameSnapshot,
    SessionManager,
)
from baseball.model.enums import GameMode
from baseball.model.rules import GameRules
from baseball.stats.repository import StatsRepository
from baseball.view.game_view import GameView, build_game_embed
from baseball.view.lobby_view import LobbyView, build_lobby_embed
from baseball.view.secret_modal import SecretSetupView, build_setup_embed
from baseball.view.stats_view import StatsView, prepare_stats_payload

logger = logging.getLogger(__name__)

_MODE_CHOICES: list[app_commands.Choice[str]] = [
    app_commands.Choice(name="1:1 PvP (2명)", value=GameMode.DUEL.value),
    app_commands.Choice(
        name=f"다인 PvP ({GameMode.MULTI.min_players}~{GameMode.MULTI.max_players}명)",
        value=GameMode.MULTI.value,
    ),
    app_commands.Choice(
        name=f"PvE (컴퓨터 대결, {GameRules.PVE_MAX_ATTEMPTS}회 제한)",
        value=GameMode.PVE.value,
    ),
]


def build_help_embed() -> discord.Embed:
    """숫자야구 규칙과 슬래시 커맨드 사용법을 안내하는 Embed를 생성한다."""
    embed = discord.Embed(
        title="📘 숫자야구 Discord 봇 도움말",
        description=(
            f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 사이의 중복 없는 "
            f"**{GameRules.DIGITS}자리 숫자**를 맞히는 게임이다."
        ),
        color=discord.Color.teal(),
    )
    embed.add_field(
        name="기본 규칙",
        value=(
            "• 숫자와 자리가 모두 맞으면 **S(스트라이크)**, 숫자만 맞으면 **B(볼)**\n"
            "• 둘 다 0개이면 **OUT!!**\n"
            "• 형식 오류 입력 시 턴·시도 횟수·남은 시간은 유지된다.\n"
            f"• 턴당 제한 시간은 **{GameRules.TURN_SECONDS}초**이며 초과 시 기권과 동일하게 처리된다."
        ),
        inline=False,
    )
    embed.add_field(
        name="게임 모드",
        value=(
            "• **1:1 PvP** (2명): 서로의 비밀 숫자를 먼저 맞히면 승리\n"
            f"• **다인 PvP** ({GameMode.MULTI.min_players}~{GameMode.MULTI.max_players}명): "
            "생존 상대를 지목해 공격하고 최후의 1인이 우승\n"
            f"• **PvE** (1명): **{GameRules.PVE_MAX_ATTEMPTS}회** 이내에 컴퓨터의 숫자를 맞히면 승리"
        ),
        inline=False,
    )
    embed.add_field(
        name="명령어",
        value=(
            "• `/숫자야구 [모드]` — 현재 채널에 게임 로비 생성\n"
            "• `/전적 [모드]` — `stats.csv` 누적 전적 및 승률 그래프 조회\n"
            "• `/게임취소` — 현재 채널의 활성 게임 취소(무효 처리)\n"
            "• `/도움말` — 규칙 및 명령어 안내"
        ),
        inline=False,
    )
    embed.set_footer(text="비밀 숫자는 본인에게만 보이는 모달 팝업으로 안전하게 입력한다.")
    return embed


class _ChannelGameUI:
    """단일 채널 게임의 Embed·View 상태를 GameSnapshot에 맞춰 직렬 동기화한다."""

    def __init__(
        self,
        session_manager: SessionManager,
        controller: GameController,
    ) -> None:
        self._session_manager = session_manager
        self._controller = controller
        self._message: discord.Message | None = None
        self._managed_view: discord.ui.View | None = None
        self._last_stage: ControllerStage = controller.stage
        self._last_render_key: tuple[object, ...] | None = None
        self._message_missing: bool = False
        self._sync_lock: asyncio.Lock = asyncio.Lock()

    def attach_message(self, message: discord.Message) -> None:
        """게임 패널을 갱신할 Discord 원본 메시지를 연결한다."""
        self._message = message

    def _stop_managed_view(self) -> None:
        if self._managed_view is not None:
            self._managed_view.stop()
            self._managed_view = None

    @staticmethod
    def _make_render_key(snapshot: GameSnapshot) -> tuple[object, ...]:
        current_id = snapshot.current_player.user_id if snapshot.current_player else None
        winner_id = snapshot.winner.user_id if snapshot.winner else None
        return (
            snapshot.stage,
            snapshot.secret_ready_ids,
            current_id,
            snapshot.attempts,
            snapshot.deadline_unix,
            tuple(p.alive for p in snapshot.players),
            snapshot.logs[-1] if snapshot.logs else None,
            len(snapshot.logs),
            snapshot.event_message,
            winner_id,
            snapshot.stats_save_error,
        )

    async def handle_game_started(self, snapshot: GameSnapshot) -> None:
        """PvE 즉시 시작 시 LobbyView 콜백에서 중복 갱신을 피해 게임 화면으로 전환한다."""
        await self.on_snapshot(snapshot)

    async def on_snapshot(self, snapshot: GameSnapshot) -> None:
        """컨트롤러 상태 변경 스냅샷을 수신해 채널 메시지를 안전하게 갱신한다."""
        should_abort_missing = False
        async with self._sync_lock:
            prev_stage = self._last_stage
            self._last_stage = snapshot.stage

            if snapshot.stage in (ControllerStage.FINISHED, ControllerStage.ABORTED):
                self._stop_managed_view()
                self._session_manager.remove(self._controller.channel_id, self._controller)

            if snapshot.stage is ControllerStage.LOBBY:
                return

            if prev_stage is ControllerStage.LOBBY and snapshot.stage is ControllerStage.SETUP:
                return

            render_key = self._make_render_key(snapshot)
            if render_key == self._last_render_key:
                return

            if self._message is None or self._message_missing:
                return

            if snapshot.stage is ControllerStage.SETUP:
                embed = build_setup_embed(snapshot)
                next_view: discord.ui.View | None = SecretSetupView(self._controller)
            elif snapshot.stage is ControllerStage.PLAYING:
                embed = build_game_embed(snapshot)
                next_view = GameView(self._controller)
            else:
                embed = build_game_embed(snapshot)
                next_view = None

            try:
                await self._message.edit(embed=embed, view=next_view)
            except discord.NotFound:
                self._message_missing = True
                self._stop_managed_view()
                if next_view is not None:
                    next_view.stop()
                logger.warning(
                    "채널(%s)의 게임 메시지를 찾을 수 없어 세션을 정리한다.",
                    self._controller.channel_id,
                )
                should_abort_missing = snapshot.is_active
            except discord.HTTPException as exc:
                if next_view is not None:
                    next_view.stop()
                logger.warning(
                    "채널(%s) 게임 메시지 갱신 실패: %s",
                    self._controller.channel_id,
                    exc,
                )
            else:
                self._stop_managed_view()
                self._managed_view = next_view
                self._last_render_key = render_key

        if should_abort_missing:
            await self._controller.cancel_game(
                reason="게임 메시지가 삭제되어 무효 처리되었다."
            )
            self._session_manager.remove(self._controller.channel_id, self._controller)


class NumberBaseballBot(discord.Client):
    """숫자야구 슬래시 커맨드와 채널별 세션을 관리하는 Discord 클라이언트."""

    def __init__(
        self,
        *,
        stats_path: str | Path = "stats.csv",
        test_guild_id: int | None = None,
    ) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)

        self.tree: app_commands.CommandTree = app_commands.CommandTree(self)
        self.stats_repository: StatsRepository = StatsRepository(stats_path)
        self.session_manager: SessionManager = SessionManager(self.stats_repository)
        self._test_guild_id: int | None = test_guild_id
        self._register_commands()

    def _register_commands(self) -> None:
        """봇의 슬래시 커맨드(/숫자야구, /전적, /게임취소, /도움말)를 등록한다."""

        @self.tree.command(name="숫자야구", description="현재 채널에 숫자야구 게임 로비를 연다.")
        @app_commands.rename(mode="모드")
        @app_commands.describe(mode="플레이할 게임 모드를 선택한다.")
        @app_commands.choices(mode=_MODE_CHOICES)
        async def start_baseball(
            interaction: discord.Interaction,
            mode: app_commands.Choice[str],
        ) -> None:
            channel_id = interaction.channel_id
            if channel_id is None:
                await interaction.response.send_message(
                    "⚠️ 채널 정보를 확인할 수 없다.",
                    ephemeral=True,
                )
                return

            selected_mode = GameMode(mode.value)
            try:
                controller = self.session_manager.create(
                    channel_id=channel_id,
                    mode=selected_mode,
                    host_id=interaction.user.id,
                    host_name=interaction.user.display_name,
                )
            except RuntimeError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return

            channel_ui = _ChannelGameUI(self.session_manager, controller)
            controller.set_state_callback(channel_ui.on_snapshot)
            lobby_view = LobbyView(
                controller,
                on_state_updated=None,
                on_game_started=channel_ui.handle_game_started,
            )

            try:
                await interaction.response.send_message(
                    embed=build_lobby_embed(controller.snapshot),
                    view=lobby_view,
                )
                original_message = await interaction.original_response()
            except discord.HTTPException:
                lobby_view.stop()
                self.session_manager.remove(channel_id, controller)
                await controller.cancel_game(reason="로비 메시지 전송에 실패했다.")
                raise

            channel_ui.attach_message(original_message)

        @self.tree.command(name="전적", description="모드별 누적 전적과 승률 그래프를 조회한다.")
        @app_commands.rename(mode="모드")
        @app_commands.describe(mode="조회할 게임 모드를 선택한다. (기본: 1:1 PvP)")
        @app_commands.choices(mode=_MODE_CHOICES)
        async def show_stats(
            interaction: discord.Interaction,
            mode: app_commands.Choice[str] | None = None,
        ) -> None:
            await interaction.response.defer()
            initial_mode = GameMode(mode.value) if mode is not None else GameMode.DUEL
            try:
                embed, chart_file = await prepare_stats_payload(
                    self.stats_repository,
                    initial_mode,
                )
            except (OSError, ValueError) as exc:
                logger.warning("전적 파일 조회 실패: %s", exc)
                await interaction.followup.send(
                    f"⚠️ 전적 파일({self.stats_repository.file_path.name})을 읽을 수 없다: {exc}"
                )
                return

            stats_view = StatsView(self.stats_repository, initial_mode=initial_mode)
            if chart_file is not None:
                stats_view.message = await interaction.followup.send(
                    embed=embed,
                    view=stats_view,
                    file=chart_file,
                    wait=True,
                )
            else:
                stats_view.message = await interaction.followup.send(
                    embed=embed,
                    view=stats_view,
                    wait=True,
                )

        @self.tree.command(
            name="게임취소",
            description="현재 채널에서 진행 중인 숫자야구 게임을 취소하고 무효 처리한다.",
        )
        async def cancel_baseball(interaction: discord.Interaction) -> None:
            channel_id = interaction.channel_id
            if channel_id is None:
                await interaction.response.send_message(
                    "⚠️ 채널 정보를 확인할 수 없다.",
                    ephemeral=True,
                )
                return

            controller = self.session_manager.get(channel_id)
            if controller is None or not controller.is_active:
                await interaction.response.send_message(
                    "⚠️ 현재 채널에 취소할 진행 중인 게임이 없다.",
                    ephemeral=True,
                )
                return

            try:
                await controller.cancel_game(
                    interaction.user.id,
                    reason=(
                        f"{interaction.user.display_name}님이 "
                        "/게임취소 명령어로 게임을 취소하여 무효 처리되었다."
                    ),
                )
            except PermissionError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return

            self.session_manager.remove(channel_id, controller)
            await interaction.response.send_message(
                "게임을 취소하고 무효 처리했다.",
                ephemeral=True,
            )

        @self.tree.command(name="도움말", description="숫자야구 규칙과 명령어 사용법을 안내한다.")
        async def show_help(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(
                embed=build_help_embed(),
                ephemeral=True,
            )

    async def setup_hook(self) -> None:
        """봇 기동 시 슬래시 커맨드를 테스트 서버 또는 전역으로 동기화한다."""
        if self._test_guild_id is not None:
            guild = discord.Object(id=self._test_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info(
                "테스트 서버(%s)에 슬래시 커맨드 %d개를 동기화했다.",
                self._test_guild_id,
                len(synced),
            )
        else:
            synced = await self.tree.sync()
            logger.info("전역 슬래시 커맨드 %d개를 동기화했다.", len(synced))

    async def on_ready(self) -> None:
        """봇 로그인 완료 시 접속 정보를 로그에 출력한다."""
        if self.user is not None:
            logger.info(
                "숫자야구 봇 로그인 완료: %s (ID: %s, 서버 수: %d)",
                self.user.name,
                self.user.id,
                len(self.guilds),
            )

    async def close(self) -> None:
        """봇 종료 시 모든 활성 게임의 타이머와 AI 태스크를 안전하게 정리한다."""
        await self.session_manager.abort_all(reason="봇 종료로 인해 게임이 무효 처리되었다.")
        await super().close()


def run_discord_bot(
    token: str,
    stats_path: str | Path = "stats.csv",
    test_guild_id: int | None = None,
) -> None:
    """전달된 토큰과 전적 경로로 Discord 숫자야구 봇을 실행한다."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    bot = NumberBaseballBot(
        stats_path=stats_path,
        test_guild_id=test_guild_id,
    )
    bot.run(token, log_handler=None)
