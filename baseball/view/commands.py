"""Discord 봇 실행, 슬래시 커맨드 등록, 게임 화면 갱신을 담당하는 모듈."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiohttp
import discord
from discord import app_commands

from baseball.controller.game_controller import (
    SETUP_TIMEOUT_SECONDS,
    ControllerStage,
    GameController,
    GameRegistry,
    GameSnapshot,
)
from baseball.model.enums import GameMode
from baseball.model.rules import GameRules
from baseball.stats.repository import StatsRepository
from baseball.view.game_view import GameView, build_game_embed
from baseball.view.lobby_view import LobbyView, build_lobby_embed
from baseball.view.secret_modal import SecretSetupView, build_setup_embed
from baseball.view.stats_view import StatsView, prepare_stats_payload

_logger = logging.getLogger(__name__)

_MODE_CHOICES = [
    app_commands.Choice(name="1:1 PvP (2명)", value=GameMode.DUEL.value),
    app_commands.Choice(
        name=f"다인 PvP ({GameMode.MULTI.min_players}~{GameMode.MULTI.max_players}명)",
        value=GameMode.MULTI.value,
    ),
    app_commands.Choice(
        name=f"PvE (컴퓨터 상대, {GameRules.PVE_MAX_ATTEMPTS}회 제한)",
        value=GameMode.PVE.value,
    ),
]


def build_help_embed() -> discord.Embed:
    """게임 규칙과 명령어를 안내하는 Embed를 생성한다."""
    embed = discord.Embed(
        title="⚾ 숫자야구 도움말",
        description=(
            f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 중 서로 다른 숫자 "
            f"{GameRules.DIGITS}자리를 맞히는 게임이다."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="명령어",
        value=(
            "`/숫자야구` 모드를 골라 게임 로비를 연다\n"
            "`/전적` 모드별 전적 순위와 승률 그래프를 본다\n"
            "`/도움말` 이 안내를 본다"
        ),
        inline=False,
    )
    embed.add_field(
        name="판정",
        value=(
            "숫자와 자리가 모두 맞으면 스트라이크(S), 숫자만 맞으면 볼(B)이다.\n"
            "하나도 맞지 않으면 `OUT!!`으로 표시한다."
        ),
        inline=False,
    )
    embed.add_field(
        name="모드",
        value=(
            "**1:1 PvP** 서로의 비밀 숫자를 번갈아 추측하고 먼저 맞히면 이긴다.\n"
            f"**다인 PvP** {GameMode.MULTI.min_players}~{GameMode.MULTI.max_players}명이 "
            "상대를 지목해 추측한다. 숫자를 맞히면 그 상대가 탈락하고 마지막 1명이 우승한다.\n"
            f"**PvE** 컴퓨터의 숫자를 {GameRules.PVE_MAX_ATTEMPTS}회 안에 맞힌다."
        ),
        inline=False,
    )
    embed.add_field(
        name="진행",
        value=(
            f"비밀 숫자는 본인에게만 보이는 입력창으로 {SETUP_TIMEOUT_SECONDS}초 안에 정한다. "
            "모두 정하지 않으면 무효가 된다.\n"
            f"턴마다 {GameRules.TURN_SECONDS}초 안에 입력해야 하고, 시간이 지나면 기권으로 처리된다.\n"
            "형식이 잘못된 입력은 턴과 남은 시간을 그대로 둔다.\n"
            "무효가 된 게임은 전적에 기록되지 않는다."
        ),
        inline=False,
    )
    return embed


class GameScreen:
    """게임 한 판을 보여 주는 채널 메시지를 최신 상태로 고쳐 그리는 클래스.

    명령 응답을 고치는 방식은 명령 실행 후 15분까지만 허용된다. 그래서 봇 권한으로
    채널 메시지를 직접 고치고, 봇이 그 채널을 볼 수 없을 때만 명령 응답 방식으로 바꾼다.
    """

    def __init__(self, controller: GameController, interaction: discord.Interaction) -> None:
        self._controller: GameController = controller
        self._interaction: discord.Interaction = interaction
        self._message: discord.PartialMessage | None = None
        self._view: discord.ui.View | None = None
        self._rendered: GameSnapshot | None = None
        self._closed: bool = False
        self._lock: asyncio.Lock = asyncio.Lock()

    def attach(self, message: discord.PartialMessage) -> None:
        """봇 권한으로 직접 고칠 채널 메시지를 지정한다."""
        self._message = message

    async def render(self, snapshot: GameSnapshot | None = None) -> None:
        """컨트롤러의 지금 상태를 채널 메시지에 반영한다.

        넘겨받은 상태 대신 항상 지금 상태를 다시 읽으므로, 갱신 요청이 겹쳐도
        오래된 화면이 나중에 덮어쓰지 않는다. 로비 화면은 LobbyView가 버튼 응답으로
        직접 고치므로 여기서는 건너뛴다.
        """
        async with self._lock:
            current = self._controller.snapshot
            if self._closed or current.stage is ControllerStage.LOBBY or current == self._rendered:
                return

            embed, view = self._build(current)
            try:
                await self._edit(embed, view)
            except discord.HTTPException as exc:
                if view is not None:
                    view.stop()
                if not (isinstance(exc, discord.NotFound) or exc.status == 401):
                    raise
                # 메시지가 지워졌거나 더는 고칠 수 없으면 게임을 보여 줄 화면이 없다.
                self._closed = True
                if self._view is not None:
                    self._view.stop()
                await self._controller.cancel_game(
                    reason="게임 메시지를 수정할 수 없어 무효 처리되었다."
                )
                return

            previous, self._view = self._view, view
            if previous is not None:
                previous.stop()
            self._rendered = current

    def _build(self, snapshot: GameSnapshot) -> tuple[discord.Embed, discord.ui.View | None]:
        """진행 단계에 맞는 Embed와 버튼 View를 만든다."""
        if snapshot.stage is ControllerStage.SETUP:
            return build_setup_embed(snapshot), SecretSetupView(self._controller)
        if snapshot.stage is ControllerStage.PLAYING:
            return build_game_embed(snapshot), GameView(self._controller)
        return build_game_embed(snapshot), None

    async def _edit(self, embed: discord.Embed, view: discord.ui.View | None) -> None:
        if self._message is not None:
            try:
                await self._message.edit(embed=embed, view=view)
                return
            except discord.Forbidden:
                _logger.warning(
                    "채널 %s의 메시지를 직접 수정할 권한이 없어 명령 응답 수정 방식으로 바꾼다. "
                    "이 방식은 명령 실행 후 15분까지만 동작한다.",
                    self._controller.channel_id,
                )
                self._message = None
        await self._interaction.edit_original_response(embed=embed, view=view)


class NumberBaseballBot(discord.Client):
    """숫자야구 슬래시 커맨드를 제공하는 Discord 봇."""

    def __init__(
        self,
        stats_path: str | Path = "stats.csv",
        test_guild_id: int | None = None,
    ) -> None:
        # 슬래시 커맨드와 버튼만 쓰므로 메시지 내용 읽기 권한은 요청하지 않는다.
        super().__init__(intents=discord.Intents.default())
        self.repository: StatsRepository = StatsRepository(stats_path)
        self.registry: GameRegistry = GameRegistry(self.repository)
        self.tree: app_commands.CommandTree = app_commands.CommandTree(self)
        self._test_guild_id: int | None = test_guild_id
        self._ready_announced: bool = False
        self._games_aborted: bool = False
        self._register_commands()
        self.tree.error(self._on_command_error)

    def _register_commands(self) -> None:
        @self.tree.command(name="숫자야구", description="숫자야구 게임 로비를 연다.")
        @app_commands.guild_only()
        @app_commands.rename(mode="모드")
        @app_commands.describe(mode="진행할 게임 모드")
        @app_commands.choices(mode=_MODE_CHOICES)
        async def start_command(
            interaction: discord.Interaction,
            mode: app_commands.Choice[str],
        ) -> None:
            await self.open_lobby(interaction, GameMode(mode.value))

        @self.tree.command(name="전적", description="모드별 전적 순위와 승률 그래프를 보여 준다.")
        async def stats_command(interaction: discord.Interaction) -> None:
            await self.show_stats(interaction)

        @self.tree.command(name="도움말", description="숫자야구 규칙과 명령어를 안내한다.")
        async def help_command(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(embed=build_help_embed(), ephemeral=True)

    async def open_lobby(self, interaction: discord.Interaction, mode: GameMode) -> None:
        """명령을 실행한 채널에 로비를 열고, 게임 화면이 그 메시지를 따라가게 연결한다."""
        channel_id = interaction.channel_id
        if channel_id is None:
            await interaction.response.send_message(
                "⚠️ 채널 안에서만 게임을 열 수 있다.",
                ephemeral=True,
            )
            return

        try:
            controller = self.registry.create(
                channel_id,
                mode,
                interaction.user.id,
                interaction.user.display_name,
            )
        except RuntimeError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        screen = GameScreen(controller, interaction)
        view = LobbyView(controller, on_game_started=screen.render)
        try:
            await interaction.response.send_message(
                embed=build_lobby_embed(controller.snapshot),
                view=view,
            )
            message = await interaction.original_response()
        except discord.HTTPException:
            view.stop()
            await controller.cancel_game(reason="로비 메시지를 보내지 못해 취소되었다.")
            raise

        # 명령 응답이 아니라 채널 메시지로 다루어야 15분이 지난 뒤에도 화면을 고칠 수 있다.
        screen.attach(self.get_partial_messageable(channel_id).get_partial_message(message.id))
        controller.set_snapshot_handler(screen.render)

    async def show_stats(self, interaction: discord.Interaction) -> None:
        """stats.csv에서 Discord 전적을 읽어 순위표와 그래프를 보여 준다."""
        # 파일 읽기와 그래프 생성이 3초를 넘길 수 있으므로 먼저 응답을 미뤄 둔다.
        await interaction.response.defer()
        try:
            embed, chart_file = await prepare_stats_payload(self.repository, GameMode.DUEL)
        except (OSError, ValueError) as exc:
            await interaction.followup.send(
                f"⚠️ 전적 파일을 읽을 수 없다: {exc}",
                ephemeral=True,
            )
            return

        view = StatsView(self.repository, GameMode.DUEL)
        if chart_file is not None:
            view.message = await interaction.followup.send(
                embed=embed, view=view, file=chart_file, wait=True
            )
        else:
            view.message = await interaction.followup.send(embed=embed, view=view, wait=True)

    async def _on_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        """명령 처리 중 오류가 나면 기록을 남기고 사용자에게 안내한다."""
        if isinstance(error, app_commands.NoPrivateMessage):
            message = "⚠️ 이 명령어는 서버 채널에서만 사용할 수 있다."
        else:
            _logger.error("명령어 처리 중 오류가 발생했다.", exc_info=error)
            message = "⚠️ 명령을 처리하는 중 오류가 발생했다. 잠시 후 다시 시도한다."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass

    async def setup_hook(self) -> None:
        """로그인 직후 슬래시 커맨드를 Discord에 등록한다."""
        if self._test_guild_id is not None:
            guild = discord.Object(id=self._test_guild_id)
            self.tree.copy_global_to(guild=guild)
            try:
                synced = await self.tree.sync(guild=guild)
            except discord.HTTPException as exc:
                print(f"[경고] TEST_GUILD_ID({self._test_guild_id}) 서버에 명령어를 등록하지 못했다: {exc}")
                print("[안내] 서버 ID가 맞는지, 봇이 그 서버에 초대되어 있는지 확인한다.")
                print("[안내] 대신 전체 서버용으로 등록을 시도한다.")
                self.tree.clear_commands(guild=guild)
            else:
                print(f"[안내] 테스트 서버에 명령어 {len(synced)}개를 등록했다. 바로 사용할 수 있다.")
                return

        try:
            synced = await self.tree.sync()
        except discord.HTTPException as exc:
            print(f"[경고] 명령어를 등록하지 못했다: {exc}")
            return
        print(
            f"[안내] 전체 서버용 명령어 {len(synced)}개를 등록했다. "
            "처음 등록하면 표시되기까지 시간이 걸릴 수 있다."
        )

    async def on_ready(self) -> None:
        if self._ready_announced:
            return
        self._ready_announced = True
        print(f"[안내] {self.user} 계정으로 로그인했다. 서버 {len(self.guilds)}곳에 연결되어 있다.")
        print("[안내] 종료하려면 Ctrl+C를 누른다.")

    async def close(self) -> None:
        """봇을 끄기 전에 진행 중인 게임을 무효 처리해 전적에 남지 않게 한다."""
        if not self._games_aborted:
            self._games_aborted = True
            try:
                count = await self.registry.abort_all("봇이 종료되어 게임이 무효 처리되었다.")
            except Exception:
                _logger.exception("진행 중인 게임을 정리하지 못했다.")
            else:
                if count:
                    print(f"[안내] 진행 중이던 게임 {count}개를 무효 처리했다.")
        await super().close()


def run_discord_bot(
    token: str,
    stats_path: str | Path = "stats.csv",
    test_guild_id: int | None = None,
) -> None:
    """Discord 봇을 실행한다. Ctrl+C로 끌 때까지 돌아오지 않는다.

    토큰이 틀리면 discord.LoginFailure가 발생하고, 호출한 쪽(main.py)이 콘솔 모드로 전환한다.
    """
    bot = NumberBaseballBot(stats_path, test_guild_id)
    try:
        bot.run(token)
    except (aiohttp.ClientError, OSError) as exc:
        print(f"[오류] Discord 서버에 연결하지 못했다: {exc}")
        print("[안내] 인터넷 연결을 확인한 뒤 다시 실행한다.")
        return
    except discord.HTTPException as exc:
        print(f"[오류] Discord 요청이 실패했다: {exc}")
        return
    print("[안내] 봇을 종료했다.")
