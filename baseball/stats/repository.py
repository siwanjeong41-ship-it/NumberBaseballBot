"""CSV 파일 기반 전적 저장소 및 승률 그래프 생성 모듈."""

from __future__ import annotations

from collections.abc import Sequence
import io
import os
from pathlib import Path
import tempfile
import threading
from typing import Final

from baseball.model.enums import GameMode
from baseball.model.player import Player
from baseball.stats.player_stats import PlayerStats

CSV_HEADER: Final[str] = "mode,plays,wins,name"
DEFAULT_CHART_TOP_N: Final[int] = 10


def _select_korean_font_family() -> str | None:
    """설치된 폰트 중 한글 출력을 지원하는 첫 번째 폰트 이름을 반환한다."""
    from matplotlib import font_manager

    installed = {font.name for font in font_manager.fontManager.ttflist}
    for candidate in (
        "Malgun Gothic",
        "AppleGothic",
        "NanumGothic",
        "Noto Sans CJK KR",
    ):
        if candidate in installed:
            return candidate
    return None


def build_win_rate_chart(
    mode: GameMode,
    stats_list: Sequence[PlayerStats],
    *,
    top_n: int = DEFAULT_CHART_TOP_N,
) -> io.BytesIO | None:
    """모드별 승률 순위 막대 그래프를 메모리 PNG 버퍼로 생성한다.

    전적 데이터가 비어 있으면 None을 반환한다. 전역 pyplot 상태를 사용하지 않아
    멀티스레드·비동기 환경에서도 안전하게 호출할 수 있다.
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
    font_family = _select_korean_font_family()
    font_props = (
        FontProperties(family=font_family)
        if font_family is not None
        else FontProperties()
    )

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
        "승률 (%)" if font_family is not None else "Win Rate (%)",
        fontproperties=font_props,
        fontsize=10,
    )
    title_text = (
        f"{mode.display_name} 승률 순위 (상위 {len(targets)}명)"
        if font_family is not None
        else f"{mode.value} Win Rate Ranking (Top {len(targets)})"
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
            if font_family is not None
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


class StatsRepository:
    """stats.csv 파일에 모드별 전적을 저장·조회·시각화하는 저장소 클래스."""

    def __init__(self, file_path: str | Path = "stats.csv") -> None:
        """전적 파일 경로를 설정하고 동시성 제어용 락을 초기화한다."""
        self._file_path: Path = Path(file_path)
        self._lock: threading.Lock = threading.Lock()

    @property
    def file_path(self) -> Path:
        """관리 중인 CSV 파일 경로를 반환한다."""
        return self._file_path

    def record_result(
        self,
        mode: GameMode,
        players: Sequence[Player],
        winner: Player | None,
    ) -> None:
        """정상 종료된 게임 결과를 반영해 stats.csv에 원자적으로 저장한다.

        컴퓨터(AI) 플레이어는 전적에서 제외하며, 참가자 전원 plays + 1, 승자 wins + 1을 기록한다.
        """
        if not isinstance(mode, GameMode):
            raise TypeError("mode는 GameMode 열거형이어야 한다.")
        if isinstance(players, (str, bytes)):
            raise TypeError("players는 Player 시퀀스여야 한다.")

        player_list = list(players)
        for player in player_list:
            if not isinstance(player, Player):
                raise TypeError("players의 모든 원소는 Player 객체여야 한다.")

        participants = [player for player in player_list if not player.is_computer]
        if not participants:
            raise ValueError("기록할 플레이어가 1명 이상 필요하다.")

        participant_names = {player.name for player in participants}
        if len(participant_names) != len(participants):
            raise ValueError("동일한 이름의 참가자를 중복 기록할 수 없다.")

        if winner is not None and not isinstance(winner, Player):
            raise TypeError("winner는 Player 객체 또는 None이어야 한다.")

        winner_name: str | None = None
        if winner is not None and not winner.is_computer:
            if winner.name not in participant_names:
                raise ValueError("승자는 참가자 목록에 포함되어야 한다.")
            winner_name = winner.name

        with self._lock:
            table = self._read_table()
            mode_entries = table[mode]

            for player in participants:
                current = mode_entries.get(player.name, PlayerStats.empty(player.name))
                won = winner_name is not None and player.name == winner_name
                mode_entries[player.name] = current.add_result(won)

            self._write_table(table)

    def load_stats(self) -> dict[GameMode, tuple[PlayerStats, ...]]:
        """모든 모드의 전적을 파일에서 다시 읽어 정렬된 불변 튜플 매핑으로 반환한다.

        정렬 기준은 승리 수 내림차순, 승률 내림차순, 이름 오름차순이다.
        """
        with self._lock:
            table = self._read_table()

        return {
            mode: tuple(self._sort_entries(table[mode]))
            for mode in GameMode
        }

    def render_mode_chart(
        self,
        mode: GameMode,
        *,
        top_n: int = DEFAULT_CHART_TOP_N,
    ) -> io.BytesIO | None:
        """지정 모드의 최신 전적을 불러와 승률 순위 PNG 그래프 버퍼를 반환한다."""
        stats_map = self.load_stats()
        return build_win_rate_chart(mode, stats_map[mode], top_n=top_n)

    def _read_table(self) -> dict[GameMode, dict[str, PlayerStats]]:
        """CSV 파일을 줄 단위로 파싱하여 모드별·이름별 전적 테이블을 구성한다."""
        table: dict[GameMode, dict[str, PlayerStats]] = {
            mode: {} for mode in GameMode
        }
        if not self._file_path.exists():
            return table

        seen_first_content = False
        with self._file_path.open("r", encoding="utf-8-sig", newline="") as file:
            for raw_line in file:
                line = raw_line.rstrip("\r\n")
                if not line.strip():
                    continue

                if not seen_first_content:
                    seen_first_content = True
                    if line.strip() == CSV_HEADER:
                        continue

                parsed = self._parse_row(line)
                if parsed is None:
                    continue

                mode, row_stats = parsed
                mode_entries = table[mode]
                existing = mode_entries.get(row_stats.name)
                if existing is None:
                    mode_entries[row_stats.name] = row_stats
                else:
                    mode_entries[row_stats.name] = PlayerStats(
                        name=row_stats.name,
                        plays=existing.plays + row_stats.plays,
                        wins=existing.wins + row_stats.wins,
                    )

        return table

    def _parse_row(self, line: str) -> tuple[GameMode, PlayerStats] | None:
        """CSV 한 줄을 파싱한다. 쉼표 포함 이름을 보존하기 위해 최대 3회만 분할한다."""
        parts = line.split(",", 3)
        if len(parts) != 4:
            return None

        mode_raw, plays_raw, wins_raw, name_raw = parts
        try:
            mode = GameMode(mode_raw.strip())
        except ValueError:
            return None

        plays_str = plays_raw.strip()
        wins_str = wins_raw.strip()
        if not (
            plays_str.isascii()
            and plays_str.isdigit()
            and wins_str.isascii()
            and wins_str.isdigit()
        ):
            return None

        plays = int(plays_str)
        wins = int(wins_str)
        name = name_raw.strip()

        if plays <= 0 or wins < 0 or wins > plays or not name:
            return None

        return mode, PlayerStats(name=name, plays=plays, wins=wins)

    def _write_table(self, table: dict[GameMode, dict[str, PlayerStats]]) -> None:
        """임시 파일에 전체 CSV를 기록하고 fsync 후 os.replace로 원자적으로 교체한다."""
        parent = self._file_path.parent
        parent.mkdir(parents=True, exist_ok=True)

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=parent,
                prefix=f".{self._file_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                tmp_file.write(f"{CSV_HEADER}\n")
                for mode in GameMode:
                    for item in self._sort_entries(table[mode]):
                        tmp_file.write(
                            f"{mode.value},{item.plays},{item.wins},{item.name}\n"
                        )
                tmp_file.flush()
                os.fsync(tmp_file.fileno())

            os.replace(tmp_path, self._file_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                Path(tmp_path).unlink(missing_ok=True)

    @staticmethod
    def _sort_entries(entries: dict[str, PlayerStats]) -> list[PlayerStats]:
        """승리 수 내림차순, 승률 내림차순, 이름 오름차순으로 정렬한다."""
        return sorted(
            entries.values(),
            key=lambda item: (-item.wins, -item.win_rate, item.name),
        )