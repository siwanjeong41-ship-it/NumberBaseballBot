"""Discord 전적 조회 Embed, 승률 차트 첨부, 모드 탭 전환 View 모듈."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import discord
from discord.utils import escape_markdown

from baseball.model.enums import GameMode
from baseball.stats.chart import DEFAULT_CHART_TOP_N, build_win_rate_chart
from baseball.stats.player_stats import PlayerStats
from baseball.stats.repository import SOURCE_DISCORD, StatsRepository

_MAX_EMBED_RANK_LINES: int = 10
_BAR_LENGTH: int = 10


def _build_progress_bar(win_rate: float) -> str:
    """승률(0~100)을 10칸 텍스트 막대로 변환한다."""
    filled = round(max(0.0, min(100.0, win_rate)) / 100.0 * _BAR_LENGTH)
    return "█" * filled + "░" * (_BAR_LENGTH - filled)


def _format_rank_badge(rank: int) -> str:
    """순위에 맞는 표시 문자열을 반환한다."""
    if rank == 1:
        return "🥇"
    if rank == 2:
        return "🥈"
    if rank == 3:
        return "🥉"
    return f"`{rank:>2}위`"


def build_stats_embed(
    mode: GameMode,
    stats_list: Sequence[PlayerStats],
    *,
    chart_filename: str | None = None,
    file_name: str = "stats.csv",
    max_lines: int = _MAX_EMBED_RANK_LINES,
) -> discord.Embed:
    """지정 모드의 Discord 전적 순위표와 그래프를 담은 Embed를 생성한다."""
    embed = discord.Embed(
        title=f"📊 숫자야구 전적 — {mode.display_name}",
        color=discord.Color.blurple(),
    )

    if not stats_list:
        embed.description = "Discord에서 진행한 게임의 전적이 아직 없다."
        embed.set_footer(text=f"기준 파일: {file_name} · 정렬: 승리 수 → 승률 → 이름")
        return embed

    display_items = stats_list[:max_lines]
    lines: list[str] = []
    for rank, item in enumerate(display_items, start=1):
        bar = _build_progress_bar(item.win_rate)
        lines.append(
            f"{_format_rank_badge(rank)} **{escape_markdown(item.name)}** — "
            f"{item.wins}승/{item.plays}전 ({item.win_rate_text}) `{bar}`"
        )

    embed.description = "\n".join(lines)
    if len(stats_list) > max_lines:
        embed.add_field(
            name="안내",
            value=f"전체 {len(stats_list)}명 중 상위 {max_lines}명을 표시했다.",
            inline=False,
        )

    if chart_filename:
        embed.set_image(url=f"attachment://{chart_filename}")

    embed.set_footer(
        text=(
            f"Discord 전적 {len(stats_list)}명 · 기준 파일: {file_name} · "
            "정렬: 승리 수 → 승률 → 이름"
        )
    )
    return embed


async def prepare_stats_payload(
    repository: StatsRepository,
    mode: GameMode,
    *,
    top_n: int = DEFAULT_CHART_TOP_N,
) -> tuple[discord.Embed, discord.File | None]:
    """stats.csv에서 최신 Discord 전적을 읽어 Embed와 차트 파일을 구성한다.

    콘솔 모드에서 닉네임으로 쌓은 전적은 제외하고, Discord 사용자 ID로 기록한 전적만 보여 준다.
    파일 읽기와 그래프 생성은 봇이 멈추지 않도록 별도 스레드에서 수행한다.
    """
    stats_map = await asyncio.to_thread(repository.load_stats, SOURCE_DISCORD)
    entries = stats_map[mode]
    chart_buffer = await asyncio.to_thread(
        build_win_rate_chart,
        mode,
        entries,
        top_n=top_n,
    )

    chart_file: discord.File | None = None
    chart_filename: str | None = None
    if chart_buffer is not None:
        chart_filename = f"stats_{mode.value.lower()}.png"
        chart_file = discord.File(chart_buffer, filename=chart_filename)

    embed = build_stats_embed(
        mode,
        entries,
        chart_filename=chart_filename,
        file_name=repository.file_path.name,
    )
    return embed, chart_file


class StatsView(discord.ui.View):
    """모드별 전적 탭 전환과 최신 파일 재조회 버튼을 제공하는 Discord View."""

    def __init__(
        self,
        repository: StatsRepository,
        initial_mode: GameMode = GameMode.DUEL,
        *,
        timeout: float | None = 180,
    ) -> None:
        super().__init__(timeout=timeout)
        self._repository = repository
        self._current_mode: GameMode = initial_mode
        self.message: discord.Message | None = None
        self._sync_button_styles()

    @property
    def current_mode(self) -> GameMode:
        """현재 선택되어 표시 중인 게임 모드를 반환한다."""
        return self._current_mode

    def _sync_button_styles(self) -> None:
        button_map = (
            (GameMode.DUEL, self.duel_button),
            (GameMode.MULTI, self.multi_button),
            (GameMode.PVE, self.pve_button),
        )
        for mode, button in button_map:
            is_selected = mode is self._current_mode
            button.style = (
                discord.ButtonStyle.primary
                if is_selected
                else discord.ButtonStyle.secondary
            )
            button.disabled = is_selected

    async def _render_mode(
        self,
        interaction: discord.Interaction,
        mode: GameMode,
    ) -> None:
        """지정 모드의 최신 전적과 차트를 다시 불러와 메시지를 갱신한다."""
        await interaction.response.defer()
        try:
            embed, chart_file = await prepare_stats_payload(self._repository, mode)
        except (OSError, ValueError) as exc:
            await interaction.followup.send(
                f"⚠️ 전적 파일을 읽을 수 없다: {exc}",
                ephemeral=True,
            )
            return

        self._current_mode = mode
        self._sync_button_styles()
        await interaction.edit_original_response(
            embed=embed,
            view=self,
            attachments=[chart_file] if chart_file is not None else [],
        )

    @discord.ui.button(label="1:1 PvP", style=discord.ButtonStyle.primary, emoji="⚔️")
    async def duel_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[StatsView],
    ) -> None:
        """1:1 PvP 모드 전적으로 전환한다."""
        await self._render_mode(interaction, GameMode.DUEL)

    @discord.ui.button(label="다인 PvP", style=discord.ButtonStyle.secondary, emoji="👥")
    async def multi_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[StatsView],
    ) -> None:
        """다인 PvP 모드 전적으로 전환한다."""
        await self._render_mode(interaction, GameMode.MULTI)

    @discord.ui.button(label="PvE", style=discord.ButtonStyle.secondary, emoji="🤖")
    async def pve_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[StatsView],
    ) -> None:
        """PvE 모드 전적으로 전환한다."""
        await self._render_mode(interaction, GameMode.PVE)

    @discord.ui.button(label="새로고침", style=discord.ButtonStyle.success, emoji="🔄")
    async def refresh_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[StatsView],
    ) -> None:
        """현재 선택된 모드의 전적 파일을 다시 읽어 화면을 갱신한다."""
        await self._render_mode(interaction, self._current_mode)

    async def on_timeout(self) -> None:
        """View 만료 시 모든 버튼을 비활성화하고 원본 메시지에 반영한다."""
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

        if self.message is None:
            return
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            return
