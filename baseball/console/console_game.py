"""단독 시연 및 테스트용 콘솔(CLI) 게임 진행 모듈."""

from __future__ import annotations

from collections.abc import Callable
import getpass
import math
from pathlib import Path
import time
from typing import Final

from baseball.model.enums import GameMode, GamePhase
from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.listener import GameListener
from baseball.model.player import Player
from baseball.model.rules import GameRules
from baseball.model.secret_number import SecretNumber
from baseball.model.session import GameSession
from baseball.stats.recorder import StatsRecorder
from baseball.stats.repository import StatsRepository

InputFunc = Callable[[str], str]
OutputFunc = Callable[[str], None]
ClockFunc = Callable[[], float]

_GIVE_UP_COMMANDS: Final[frozenset[str]] = frozenset({"q", "기권"})
_CANCEL_COMMANDS: Final[frozenset[str]] = frozenset({"q", "취소"})
_CONFIRM_YES: Final[frozenset[str]] = frozenset({"y", "yes", "예", "네"})
_CONFIRM_NO: Final[frozenset[str]] = frozenset({"n", "no", "아니오", "아니요"})


class ConsoleGameListener(GameListener):
    """콘솔 환경에서 게임 세션 이벤트를 화면에 출력하는 리스너.

    전적 저장은 StatsRecorder가 맡고, 이 클래스는 저장 결과를 안내만 한다.
    """

    def __init__(
        self,
        session: GameSession,
        stats_recorder: StatsRecorder,
        stats_path: Path,
        *,
        output_fn: OutputFunc = print,
    ) -> None:
        self._session: GameSession = session
        self._stats_recorder: StatsRecorder = stats_recorder
        self._stats_path: Path = stats_path
        self._output: OutputFunc = output_fn

    def on_turn_order_decided(self, order: tuple[Player, ...]) -> None:
        """확정된 턴 순서를 출력한다."""
        order_text = " → ".join(player.name for player in order)
        self._output("")
        self._output(f"[시스템] 턴 순서: {order_text}")

    def on_turn_started(self, player: Player) -> None:
        """현재 턴 안내와 모드별 진행 상태를 출력한다."""
        self._output("")
        self._output("-" * 44)
        self._output(
            f"[턴] {player.name}님 차례이다. (제한 시간 {GameRules.TURN_SECONDS}초)"
        )
        if self._session.mode is GameMode.MULTI:
            alive = ", ".join(p.name for p in self._session.alive_players)
            eliminated = ", ".join(p.name for p in self._session.eliminated_players)
            elim_text = eliminated if eliminated else "없음"
            self._output(f"[상태] 생존: {alive} / 탈락: {elim_text}")
        elif self._session.mode is GameMode.PVE:
            remaining = self._session.remaining_attempts
            self._output(
                f"[상태] 남은 시도 횟수: {remaining}/{GameRules.PVE_MAX_ATTEMPTS}"
            )

    def on_guess_judged(
        self,
        attacker: Player,
        target: Player,
        guess: SecretNumber,
        result: GuessResult,
        remaining_attempts: int | None,
    ) -> None:
        """추측 판정 결과를 출력한다."""
        line = f"[판정] {attacker.name} → {target.name} : {guess}  결과: {result}"
        if remaining_attempts is not None:
            line += f" (남은 시도: {remaining_attempts}/{GameRules.PVE_MAX_ATTEMPTS})"
        self._output(line)

    def on_eliminated(self, player: Player) -> None:
        """다인 PvP 탈락 안내를 출력한다."""
        self._output(f"[탈락] {player.name}님이 탈락했다.")

    def on_gave_up(self, player: Player, reason: str) -> None:
        """기권 또는 시간 초과 안내를 출력한다."""
        self._output(f"[처리] {player.name}님 {reason} 처리되었다.")

    def on_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        """최종 게임 결과와 전적 저장 결과를 출력한다."""
        save_notice = self._build_save_notice()

        self._output("")
        self._output("=" * 44)
        if winner is not None:
            if self._session.mode is GameMode.MULTI:
                self._output(f"[결과] {winner.name}님 우승!")
            else:
                self._output(f"[결과] {winner.name}님 승리!")
        else:
            answer_text = str(answer) if answer is not None else "알 수 없음"
            self._output(f"[결과] 실패! 정답은 {answer_text}이다.")
        self._output(save_notice)
        self._output("=" * 44)

    def on_aborted(self) -> None:
        """게임 무효 처리 안내를 출력한다."""
        self._output("")
        self._output("[무효] 게임이 중도 취소되어 무효 처리되었다. 전적은 저장되지 않는다.")

    def _build_save_notice(self) -> str:
        """StatsRecorder의 저장 결과를 확인해 안내 문구를 만든다."""
        if self._stats_recorder.error is not None:
            return f"[경고] 전적 저장에 실패했다: {self._stats_recorder.error}"
        if self._stats_recorder.saved:
            return f"[저장] 전적을 {self._stats_path}에 기록했다."
        return "[경고] 전적이 저장되지 않았다."


class ConsoleGame:
    """단일 GameSession의 비밀 숫자 설정, 턴 진행, 기권·타임아웃을 제어하는 클래스."""

    def __init__(
        self,
        session: GameSession,
        stats_repository: StatsRepository,
        *,
        input_fn: InputFunc = input,
        secret_input_fn: InputFunc = getpass.getpass,
        output_fn: OutputFunc = print,
        clock_fn: ClockFunc = time.monotonic,
    ) -> None:
        self._session: GameSession = session
        self._stats_repository: StatsRepository = stats_repository
        self._input: InputFunc = input_fn
        self._secret_input: InputFunc = secret_input_fn
        self._output: OutputFunc = output_fn
        self._clock: ClockFunc = clock_fn
        # 전적 저장 리스너를 먼저 등록해야 화면 리스너가 저장 결과를 안내할 수 있다.
        self._stats_recorder: StatsRecorder = StatsRecorder(session, stats_repository)
        self._listener: ConsoleGameListener = ConsoleGameListener(
            session,
            self._stats_recorder,
            stats_repository.file_path,
            output_fn=output_fn,
        )
        self._session.add_listener(self._stats_recorder)
        self._session.add_listener(self._listener)

    def play(self) -> GameSession:
        """비밀 숫자 설정부터 게임 종료 또는 무효 처리까지 전체 흐름을 실행한다."""
        self._output("")
        self._output(f"=== {self._session.mode.display_name} 모드를 시작한다 ===")

        if not self._setup_secrets():
            return self._session

        self._session.start_turns()
        self._play_turns()
        return self._session

    def _setup_secrets(self) -> bool:
        """PvP 모드에서 플레이어별 비밀 숫자를 화면 노출 없이 입력받는다."""
        if self._session.is_all_secrets_set():
            if self._session.mode is GameMode.PVE:
                self._output(
                    f"[안내] 컴퓨터가 중복 없는 {GameRules.DIGITS}자리 숫자를 설정했다. "
                    f"({GameRules.PVE_MAX_ATTEMPTS}회 안에 맞혀야 한다.)"
                )
            return True

        self._output(
            "[안내] 비밀 숫자 입력 시 보안상 화면에 숫자가 표시되지 않는다. "
            "(취소: q 또는 취소)"
        )
        for player in self._session.players:
            self._output("")
            self._output(f"[{player.name}]님만 화면을 보세요.")
            while True:
                raw = self._read_secret(
                    f"{player.name}의 비밀 숫자 "
                    f"({GameRules.DIGITS}자리, 1~9, 중복 불가): "
                )
                if raw is None or raw.strip().lower() in _CANCEL_COMMANDS:
                    self._session.abort()
                    return False
                try:
                    self._session.set_secret(player, raw)
                except InvalidInputException as exc:
                    self._output(f"[경고] {exc}")
                    continue
                self._output(f"[완료] {player.name}님의 비밀 숫자가 설정되었다.")
                break

        return True

    def _play_turns(self) -> None:
        """게임이 종료 또는 무효 상태가 될 때까지 턴 루프를 수행한다."""
        while self._session.phase is GamePhase.PLAYING:
            current = self._session.current_player
            if current is None:
                break

            deadline = self._clock() + GameRules.TURN_SECONDS
            targets = self._session.get_targets(current)
            if not targets:
                break

            target, status = self._select_target(current, targets, deadline)
            if self._apply_turn_status(current, status):
                continue
            if self._session.phase is not GamePhase.PLAYING:
                return
            assert target is not None

            guess_status = self._process_guess(current, target, deadline)
            self._apply_turn_status(current, guess_status)

    def _apply_turn_status(self, current: Player, status: str) -> bool:
        """턴 중단 상태(ABORT, TIMEOUT, GIVE_UP)를 세션에 반영한다."""
        if status == "ABORT":
            self._session.abort()
            return True
        if status == "TIMEOUT":
            self._session.give_up(current, GameSession.REASON_TIMEOUT)
            return True
        if status == "GIVE_UP":
            self._session.give_up(current, GameSession.REASON_GIVE_UP)
            return True
        return False

    def _select_target(
        self,
        current: Player,
        targets: list[Player],
        deadline: float,
    ) -> tuple[Player | None, str]:
        """다인 PvP에서 공격 대상을 선택하고, 단일 상대 모드는 자동 반환한다."""
        if len(targets) == 1:
            return targets[0], "OK"

        target_summary = "  ".join(
            f"{idx}. {player.name}" for idx, player in enumerate(targets, start=1)
        )
        self._output(f"지목 가능한 상대: {target_summary}")

        while True:
            remaining = self._remaining_seconds(deadline)
            if remaining is None:
                return None, "TIMEOUT"

            raw = self._read_line(
                f"공격할 상대 번호 (1~{len(targets)}, 남은 시간 {remaining}초, 기권: q): "
            )
            if raw is None:
                return None, "ABORT"
            if self._clock() >= deadline:
                return None, "TIMEOUT"

            text = raw.strip()
            if text.lower() in _GIVE_UP_COMMANDS:
                decision = self._confirm_give_up(current, deadline)
                if decision == "CANCEL":
                    continue
                return None, decision

            if text.isascii() and text.isdigit():
                index = int(text)
                if 1 <= index <= len(targets):
                    return targets[index - 1], "OK"

            self._output(f"[경고] 1~{len(targets)} 사이의 번호를 입력해야 한다.")

    def _process_guess(
        self,
        current: Player,
        target: Player,
        deadline: float,
    ) -> str:
        """현재 턴 플레이어의 추측 숫자를 입력받아 판정한다.

        형식 오류 시 턴과 남은 제한 시간(deadline)을 유지한 채 다시 입력받는다.
        """
        target_label = f" → {target.name}" if self._session.mode is GameMode.MULTI else ""
        while True:
            remaining = self._remaining_seconds(deadline)
            if remaining is None:
                return "TIMEOUT"

            raw = self._read_line(
                f"[{current.name}{target_label}] 추측 숫자 "
                f"(남은 시간 {remaining}초, 기권: q): "
            )
            if raw is None:
                return "ABORT"
            if self._clock() >= deadline:
                return "TIMEOUT"

            text = raw.strip()
            if text.lower() in _GIVE_UP_COMMANDS:
                decision = self._confirm_give_up(current, deadline)
                if decision == "CANCEL":
                    continue
                return decision

            try:
                self._session.guess(current, target, text)
            except InvalidInputException as exc:
                self._output(f"[경고] {exc} (턴과 남은 시간은 유지된다.)")
                continue

            return "DONE"

    def _confirm_give_up(self, player: Player, deadline: float) -> str:
        """기권 의사를 재확인하고 GIVE_UP, CANCEL, TIMEOUT, ABORT 중 하나를 반환한다."""
        while True:
            remaining = self._remaining_seconds(deadline)
            if remaining is None:
                return "TIMEOUT"

            raw = self._read_line(
                f"[확인] {player.name}님 정말 기권하겠습니까? "
                f"(y/n, 남은 시간 {remaining}초): "
            )
            if raw is None:
                return "ABORT"
            if self._clock() >= deadline:
                return "TIMEOUT"

            answer = raw.strip().lower()
            if answer in _CONFIRM_YES:
                return "GIVE_UP"
            if answer in _CONFIRM_NO:
                self._output("[안내] 기권을 취소하고 게임을 계속한다.")
                return "CANCEL"
            self._output("[경고] y(예) 또는 n(아니오)을 입력해야 한다.")

    def _remaining_seconds(self, deadline: float) -> int | None:
        """남은 제한 시간을 올림 정수로 반환하며, 만료 시 None을 반환한다."""
        remaining = deadline - self._clock()
        if remaining <= 0:
            return None
        return math.ceil(remaining)

    def _read_line(self, prompt: str) -> str | None:
        """일반 입력을 읽고 Ctrl+C/EOF 발생 시 None을 반환한다."""
        try:
            return self._input(prompt)
        except (EOFError, KeyboardInterrupt):
            self._output("")
            return None

    def _read_secret(self, prompt: str) -> str | None:
        """비밀 입력(마스킹)을 읽고 Ctrl+C/EOF 발생 시 None을 반환한다."""
        try:
            return self._secret_input(prompt)
        except (EOFError, KeyboardInterrupt):
            self._output("")
            return None
