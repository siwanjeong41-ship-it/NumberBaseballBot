"""CSV 파일 기반 전적 저장소 모듈."""

from __future__ import annotations

from collections.abc import Sequence
import csv
from dataclasses import replace
import io
import os
from pathlib import Path
import tempfile
import threading
from typing import Final

from baseball.model.enums import GameMode
from baseball.model.player import Player
from baseball.stats.chart import DEFAULT_CHART_TOP_N, build_win_rate_chart
from baseball.stats.player_stats import PlayerStats

CSV_FIELDS: Final[tuple[str, ...]] = ("mode", "player_key", "name", "plays", "wins")
CSV_HEADER: Final[str] = ",".join(CSV_FIELDS)

# 이름으로만 집계하던 이전 버전의 열 순서. 읽을 때만 지원한다.
LEGACY_CSV_FIELDS: Final[tuple[str, ...]] = ("mode", "plays", "wins", "name")

SOURCE_DISCORD: Final[str] = "discord"
SOURCE_CONSOLE: Final[str] = "console"

# 엑셀에서 한글이 깨지지 않도록 BOM이 붙은 UTF-8로 저장한다.
WRITE_ENCODING: Final[str] = "utf-8-sig"
# 엑셀이 CSV를 다시 저장하면 cp949가 될 수 있어 두 인코딩을 차례로 시도한다.
READ_ENCODINGS: Final[tuple[str, ...]] = ("utf-8-sig", "cp949")
BACKUP_SUFFIX: Final[str] = ".bak"

StatsTable = dict[GameMode, dict[str, PlayerStats]]


def make_player_key(player: Player) -> str:
    """전적에서 참가자를 구분하는 키를 만든다.

    Discord 참가자는 닉네임을 바꿔도 전적이 이어지도록 사용자 ID를 쓰고,
    콘솔 참가자는 입력한 닉네임을 쓴다.
    """
    if player.user_id is not None:
        return f"{SOURCE_DISCORD}:{player.user_id}"
    return f"{SOURCE_CONSOLE}:{player.name}"


class StatsRepository:
    """stats.csv 파일에 모드별 전적을 저장·조회하는 저장소 클래스."""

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

        컴퓨터 플레이어는 전적에서 제외하며, 참가자 전원 plays + 1, 승자 wins + 1을 기록한다.
        표시 이름은 이번 게임에서 쓴 이름으로 갱신한다.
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

        keys = [make_player_key(player) for player in participants]
        if len(set(keys)) != len(keys):
            raise ValueError("동일한 참가자를 중복 기록할 수 없다.")

        if winner is not None and not isinstance(winner, Player):
            raise TypeError("winner는 Player 객체 또는 None이어야 한다.")

        winner_key: str | None = None
        if winner is not None and not winner.is_computer:
            winner_key = make_player_key(winner)
            if winner_key not in keys:
                raise ValueError("승자는 참가자 목록에 포함되어야 한다.")

        with self._lock:
            text = self._read_text()
            if text is None:
                # 읽을 수 없는 파일은 백업해 두고 새 파일로 다시 시작한다.
                self._backup_unreadable_file()
                text = ""

            table = self._parse_table(text)
            mode_entries = table[mode]
            for key, player in zip(keys, participants):
                current = mode_entries.get(key, PlayerStats.empty(key, player.name))
                renamed = replace(current, name=player.name)
                mode_entries[key] = renamed.add_result(key == winner_key)

            self._write_table(table)

    def load_stats(
        self,
        source: str | None = None,
    ) -> dict[GameMode, tuple[PlayerStats, ...]]:
        """모든 모드의 전적을 파일에서 다시 읽어 정렬된 불변 튜플 매핑으로 반환한다.

        source에 SOURCE_DISCORD 또는 SOURCE_CONSOLE을 주면 해당 출처의 전적만 반환한다.
        정렬 기준은 승리 수 내림차순, 승률 내림차순, 이름 오름차순이다.
        파일을 해석할 수 없으면 ValueError가 발생한다.
        """
        if source is not None and not isinstance(source, str):
            raise TypeError("source는 문자열 또는 None이어야 한다.")

        with self._lock:
            text = self._read_text()
        if text is None:
            raise ValueError("전적 파일의 인코딩을 해석할 수 없다.")

        table = self._parse_table(text)
        return {
            mode: tuple(
                item
                for item in self._sort_entries(table[mode])
                if source is None or item.source == source
            )
            for mode in GameMode
        }

    def render_mode_chart(
        self,
        mode: GameMode,
        *,
        top_n: int = DEFAULT_CHART_TOP_N,
        source: str | None = None,
    ) -> io.BytesIO | None:
        """지정 모드의 최신 전적을 불러와 승률 PNG 그래프 버퍼를 반환한다."""
        stats_map = self.load_stats(source)
        return build_win_rate_chart(mode, stats_map[mode], top_n=top_n)

    def _read_text(self) -> str | None:
        """파일 내용을 문자열로 읽는다.

        파일이 없으면 빈 문자열을, 지원하는 인코딩으로 해석할 수 없으면 None을 반환한다.
        """
        if not self._file_path.exists():
            return ""

        raw = self._file_path.read_bytes()
        for encoding in READ_ENCODINGS:
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return None

    def _backup_unreadable_file(self) -> None:
        """해석할 수 없는 전적 파일을 같은 폴더에 .bak 파일로 옮겨 둔다."""
        backup_path = self._file_path.with_name(self._file_path.name + BACKUP_SUFFIX)
        os.replace(self._file_path, backup_path)

    def _parse_table(self, text: str) -> StatsTable:
        """CSV 문자열을 해석해 모드별·키별 전적 테이블을 구성한다.

        형식에 맞지 않는 줄은 건너뛰고, 같은 키가 여러 줄이면 횟수를 합산한다.
        """
        table: StatsTable = {mode: {} for mode in GameMode}
        legacy_format = False

        try:
            for row in csv.reader(io.StringIO(text, newline="")):
                cells = [cell.strip() for cell in row]
                if not any(cells):
                    continue

                if tuple(cells) == CSV_FIELDS:
                    legacy_format = False
                    continue
                if tuple(cells) == LEGACY_CSV_FIELDS:
                    legacy_format = True
                    continue

                if legacy_format:
                    cells = self._convert_legacy_row(cells)

                parsed = self._parse_row(cells)
                if parsed is None:
                    continue

                mode, row_stats = parsed
                existing = table[mode].get(row_stats.key)
                if existing is not None:
                    row_stats = PlayerStats(
                        key=row_stats.key,
                        name=row_stats.name,
                        plays=existing.plays + row_stats.plays,
                        wins=existing.wins + row_stats.wins,
                    )
                table[mode][row_stats.key] = row_stats
        except csv.Error:
            # CSV로 해석할 수 없는 지점을 만나면 그 앞까지 읽은 전적만 사용한다.
            pass

        return table

    @staticmethod
    def _convert_legacy_row(cells: list[str]) -> list[str]:
        """이전 형식(mode,plays,wins,name) 한 줄을 현재 열 순서로 바꾼다.

        이전 형식에는 사용자 ID가 없으므로 콘솔 닉네임 전적으로 옮긴다.
        """
        if len(cells) < len(LEGACY_CSV_FIELDS):
            return cells

        mode_raw, plays_raw, wins_raw = cells[:3]
        name = ",".join(cells[3:])
        return [mode_raw, f"{SOURCE_CONSOLE}:{name}", name, plays_raw, wins_raw]

    @staticmethod
    def _parse_row(cells: list[str]) -> tuple[GameMode, PlayerStats] | None:
        """CSV 한 줄을 전적 객체로 바꾼다. 형식에 맞지 않으면 None을 반환한다."""
        if len(cells) != len(CSV_FIELDS):
            return None

        mode_raw, key, name, plays_raw, wins_raw = cells
        if not (
            plays_raw.isascii()
            and plays_raw.isdigit()
            and wins_raw.isascii()
            and wins_raw.isdigit()
        ):
            return None

        try:
            mode = GameMode(mode_raw)
            plays = int(plays_raw)
            wins = int(wins_raw)
            if plays <= 0:
                return None
            return mode, PlayerStats(key=key, name=name, plays=plays, wins=wins)
        except ValueError:
            return None

    def _write_table(self, table: StatsTable) -> None:
        """임시 파일에 전체 CSV를 기록하고 fsync 후 os.replace로 원자적으로 교체한다."""
        parent = self._file_path.parent
        parent.mkdir(parents=True, exist_ok=True)

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding=WRITE_ENCODING,
                newline="",
                dir=parent,
                prefix=f".{self._file_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                writer = csv.writer(tmp_file, lineterminator="\n")
                writer.writerow(CSV_FIELDS)
                for mode in GameMode:
                    for item in self._sort_entries(table[mode]):
                        writer.writerow(
                            [mode.value, item.key, item.name, item.plays, item.wins]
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
            key=lambda item: (-item.wins, -item.win_rate, item.name, item.key),
        )
