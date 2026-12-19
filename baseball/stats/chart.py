"""전적 승률 그래프(PNG)를 생성하는 모듈."""

from __future__ import annotations

from collections.abc import Sequence
import io
from pathlib import Path
from typing import TYPE_CHECKING, Final

from baseball.model.enums import GameMode
from baseball.stats.player_stats import PlayerStats

if TYPE_CHECKING:
    from matplotlib.font_manager import FontProperties

DEFAULT_CHART_TOP_N: Final[int] = 10

# 프로젝트에 한글 글꼴 파일(.ttf, .otf)을 직접 넣어 둘 수 있는 폴더.
FONT_DIR: Final[Path] = Path(__file__).resolve().parents[2] / "assets" / "fonts"

# 운영체제에 설치된 글꼴 중 한글을 표시할 수 있는 후보 목록.
KOREAN_FONT_CANDIDATES: Final[tuple[str, ...]] = (
    "Malgun Gothic",
    "AppleGothic",
    "Apple SD Gothic Neo",
    "NanumGothic",
    "NanumBarunGothic",
    "Noto Sans CJK KR",
    "Noto Sans KR",
)


def _select_korean_font() -> FontProperties | None:
    """한글을 표시할 수 있는 글꼴을 찾아 반환한다. 찾지 못하면 None을 반환한다.

    assets/fonts 폴더에 글꼴 파일이 있으면 그 파일을 먼저 쓰고,
    없으면 운영체제에 설치된 글꼴 중에서 찾는다.
    """
    from matplotlib import font_manager

    if FONT_DIR.is_dir():
        font_files = sorted(
            path
            for path in FONT_DIR.iterdir()
            if path.suffix.lower() in {".ttf", ".otf"}
        )
        if font_files:
            return font_manager.FontProperties(fname=str(font_files[0]))

    installed = {font.name for font in font_manager.fontManager.ttflist}
    for candidate in KOREAN_FONT_CANDIDATES:
        if candidate in installed:
            return font_manager.FontProperties(family=candidate)
    return None


def build_win_rate_chart(
    mode: GameMode,
    stats_list: Sequence[PlayerStats],
    *,
    top_n: int = DEFAULT_CHART_TOP_N,
) -> io.BytesIO | None:
    """모드별 승률 막대 그래프를 메모리 PNG 버퍼로 생성한다.

    전달받은 순서(승리 수 순위)대로 상위 top_n명을 그린다. 전적 데이터가 비어 있으면
    None을 반환한다. 전역 pyplot 상태를 사용하지 않아 멀티스레드·비동기 환경에서도
    안전하게 호출할 수 있다.
    """
    if not isinstance(mode, GameMode):
        raise TypeError("mode는 GameMode 열거형이어야 한다.")
    if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n < 1:
        raise ValueError("top_n은 1 이상의 정수여야 한다.")

    if not stats_list:
        return None

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.font_manager import FontProperties

    targets = list(stats_list[:top_n])
    korean_font = _select_korean_font()
    has_korean_font = korean_font is not None
    font_props = korean_font if korean_font is not None else FontProperties()

    names = [item.name for item in targets]
    win_rates = [item.win_rate for item in targets]
    colors = ["#5865F2" if idx == 0 else "#7F8CE0" for idx in range(len(targets))]

    height = max(2.8, 0.55 * len(targets) + 1.4)
    figure = Figure(figsize=(7.2, height), facecolor="white")
    FigureCanvasAgg(figure)
    ax = figure.add_subplot(111)
    ax.set_facecolor("white")

    y_positions = list(range(len(targets)))
    bars = ax.barh(y_positions, win_rates, color=colors, height=0.6)
    ax.set_yticks(y_positions)
    ax.set_yticklabels(names, fontproperties=font_props, fontsize=10)
    ax.invert_yaxis()

    ax.set_xlim(0, 128)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.set_xlabel(
        "승률 (%)" if has_korean_font else "Win Rate (%)",
        fontproperties=font_props,
        fontsize=10,
    )
    title_text = (
        f"{mode.display_name} 승률 (승리 수 순 상위 {len(targets)}명)"
        if has_korean_font
        else f"{mode.value} Win Rate (Top {len(targets)} by Wins)"
    )
    ax.set_title(
        title_text,
        fontproperties=font_props,
        fontsize=12,
        fontweight="bold",
        pad=12,
    )

    ax.grid(axis="x", linestyle="--", alpha=0.35, color="#99AAB5")
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD2D9")
    ax.spines["bottom"].set_color("#CBD2D9")

    for bar, item in zip(bars, targets):
        label = (
            f"{item.win_rate_text} ({item.wins}승/{item.plays}전)"
            if has_korean_font
            else f"{item.win_rate_text} ({item.wins}/{item.plays})"
        )
        ax.text(
            bar.get_width() + 1.8,
            bar.get_y() + bar.get_height() / 2,
            label,
            va="center",
            ha="left",
            fontproperties=font_props,
            fontsize=9,
            color="#2C2F33",
        )

    figure.tight_layout()
    buffer = io.BytesIO()
    figure.savefig(
        buffer,
        format="png",
        dpi=150,
        bbox_inches="tight",
        pad_inches=0.2,
        facecolor="white",
    )
    buffer.seek(0)
    return buffer
