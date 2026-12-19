"""숫자야구 단독 시연용 콘솔(CLI) 메인 애플리케이션 모듈."""

from __future__ import annotations

from collections.abc import Callable
import getpass
from pathlib import Path
import time
from typing import Final

from baseball.console.console_game import ConsoleGame
from baseball.model.enums import GameMode
from baseball.model.exceptions import InvalidInputException
from baseball.model.name_validator import NameValidator
from baseball.model.player import Player
from baseball.model.session import GameSession
from baseball.stats.repository import StatsRepository

InputFunc = Callable[[str], str]
OutputFunc = Callable[[str], None]
ClockFunc = Callable[[], float]

_CANCEL_KEYWORD: Final[str] = "취소"


class ConsoleApp:
    """콘솔 모드의 시작 메뉴, 게임 모드 실행, 전적 조회 흐름을 관리하는 클래스."""

    def __init__(
        self,
        stats_path: str | Path = "stats.csv",
        *,
        input_fn: InputFunc = input,
        secret_input_fn: InputFunc = getpass.getpass,
        output_fn: OutputFunc = print,
        clock_fn: ClockFunc = time.monotonic,
    ) -> None:
        self._stats_repository: StatsRepository = StatsRepository(stats_path)
        self._input: InputFunc = input_fn
        self._secret_input: InputFunc = secret_input_fn
        self._output: OutputFunc = output_fn
        self._clock: ClockFunc = clock_fn

    def run(self) -> None:
        """콘솔 메인 메뉴 루프를 실행한다."""
        while True:
            self._print_menu()
            choice = self._read_line("메뉴 번호를 선택하세요 (1/2/3/4/0): ")
            if choice is None or choice.strip() == "0":
                self._output("콘솔 모드를 종료한다.")
                return

            selected = choice.strip()
            if selected == "1":
                self._start_game(GameMode.DUEL)
            elif selected == "2":
                self._start_game(GameMode.MULTI)
            elif selected == "3":
                self._start_game(GameMode.PVE)
            elif selected == "4":
                self._show_stats()
            else:
                self._output("[경고] 1, 2, 3, 4, 0 중 하나를 입력해야 한다.")

    def _print_menu(self) -> None:
        """시작 메뉴 화면을 출력한다."""
        self._output("")
        self._output("========================================")
        self._output("      숫자야구 게임 (콘솔 모드)")
        self._output("========================================")
        self._output("1. 1:1 PvP 모드 (2명)")
        self._output(
            f"2. 다인 PvP 모드 ({GameMode.MULTI.min_players}~{GameMode.MULTI.max_players}명)"
        )
        self._output("3. PvE 모드 (컴퓨터 대결, 10회 제한)")
        self._output("4. 전적 조회")
        self._output("0. 종료")
        self._output("----------------------------------------")

    def _start_game(self, mode: GameMode) -> None:
        """참가자 인원과 이름을 입력받아 세션을 생성하고 게임을 실행한다."""
        self._output("")
        self._output(f"--- {mode.display_name} 모드 설정 (취소: {_CANCEL_KEYWORD}) ---")

        player_count = self._read_player_count(mode)
        if player_count is None:
            self._output("[안내] 게임 설정을 취소하고 메뉴로 돌아간다.")
            return

        players = self._read_players(mode, player_count)
        if players is None:
            self._output("[안내] 게임 설정을 취소하고 메뉴로 돌아간다.")
            return

        try:
            session = GameSession(mode, players)
        except InvalidInputException as exc:
            self._output(f"[경고] 게임을 시작할 수 없다: {exc}")
            return

        game = ConsoleGame(
            session,
            self._stats_repository,
            input_fn=self._input,
            secret_input_fn=self._secret_input,
            output_fn=self._output,
            clock_fn=self._clock,
        )
        game.play()

    def _read_player_count(self, mode: GameMode) -> int | None:
        """선택된 모드에 맞는 참가 인원 수를 입력받는다."""
        if mode.min_players == mode.max_players:
            return mode.min_players

        while True:
            raw = self._read_line(
                f"참가 인원 수를 입력하세요 ({mode.min_players}~{mode.max_players}): "
            )
            if raw is None or raw.strip() == _CANCEL_KEYWORD:
                return None

            text = raw.strip()
            if text.isascii() and text.isdigit():
                count = int(text)
                if mode.is_valid_player_count(count):
                    return count

            self._output(
                f"[경고] {mode.min_players}~{mode.max_players} 사이의 숫자를 입력해야 한다."
            )

    def _read_players(self, mode: GameMode, count: int) -> list[Player] | None:
        """참가자 이름을 검증하며 인원 수만큼 입력받아 Player 목록으로 반환한다."""
        players: list[Player] = []
        seen_names: set[str] = set()

        for index in range(1, count + 1):
            label = "플레이어" if count == 1 else f"유저 {index}"
            while True:
                raw = self._read_line(f"{label} 이름 (1~10자): ")
                if raw is None or raw.strip() == _CANCEL_KEYWORD:
                    return None

                try:
                    name = NameValidator.validate_single(raw)
                except InvalidInputException as exc:
                    self._output(f"[경고] {exc}")
                    continue

                if mode is GameMode.PVE and name == Player.COMPUTER_NAME:
                    self._output(
                        f"[경고] PvE 모드에서는 '{Player.COMPUTER_NAME}' 이름을 사용할 수 없다."
                    )
                    continue

                if name in seen_names:
                    self._output(f"[경고] 중복된 이름은 사용할 수 없다: {name}")
                    continue

                seen_names.add(name)
                players.append(Player(name))
                break

        return players

    def _show_stats(self) -> None:
        """모드별 누적 전적을 파일에서 불러와 표 형태로 출력한다."""
        try:
            stats_map = self._stats_repository.load_stats()
        except (OSError, ValueError) as exc:
            self._output(f"[경고] 전적 파일을 읽을 수 없다: {exc}")
            self._output(f"(전적 파일 경로: {self._stats_repository.file_path})")
            return

        self._output("")
        self._output("========================================")
        self._output("             모드별 전적 조회")
        self._output("========================================")

        if all(not entries for entries in stats_map.values()):
            self._output("저장된 전적이 없다.")
            self._output(f"(전적 파일 경로: {self._stats_repository.file_path})")
            return

        for mode in GameMode:
            entries = stats_map[mode]
            self._output("")
            self._output(f"[{mode.display_name}]")
            if not entries:
                self._output("  기록 없음")
                continue

            self._output("  순위 | 이름 | 전적 | 승률")
            self._output("  --------------------------------------")
            for rank, item in enumerate(entries, start=1):
                self._output(
                    f"  {rank:>2}위 | {item.name} | "
                    f"{item.wins}승/{item.plays}전 | {item.win_rate_text}"
                )

        self._output("")
        self._output(f"(전적 파일 경로: {self._stats_repository.file_path})")

    def _read_line(self, prompt: str) -> str | None:
        """입력 한 줄을 읽고 Ctrl+C/EOF 발생 시 None을 반환한다."""
        try:
            return self._input(prompt)
        except (EOFError, KeyboardInterrupt):
            self._output("")
            return None
