"""숫자야구 게임 세션의 진행 상태와 규칙을 제어하는 엔진 모듈."""

from __future__ import annotations

from collections.abc import Sequence
import random as _random
from typing import ClassVar

from baseball.model.enums import GameMode, GamePhase
from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.listener import GameListener
from baseball.model.name_validator import NameValidator
from baseball.model.player import Player
from baseball.model.rules import GameRules
from baseball.model.secret_number import SecretNumber


class GameSession:
    """단일 게임 세션의 턴 순서, 판정, 탈락, 기권, 무효 처리를 관리한다."""

    REASON_GIVE_UP: ClassVar[str] = "기권"
    REASON_TIMEOUT: ClassVar[str] = "시간 초과"

    def __init__(
        self,
        mode: GameMode,
        players: Sequence[Player],
        *,
        rng: _random.Random | None = None,
        computer: Player | None = None,
    ) -> None:
        """게임 모드와 참가자 목록을 검증하고 SETUP 상태로 세션을 초기화한다."""
        if not isinstance(mode, GameMode):
            raise TypeError("mode는 GameMode 열거형이어야 한다.")

        player_tuple = tuple(players)
        if not mode.is_valid_player_count(len(player_tuple)):
            raise InvalidInputException(
                f"{mode.display_name} 모드는 "
                f"{mode.min_players}~{mode.max_players}명의 참가자가 필요하다."
            )

        for player in player_tuple:
            if not isinstance(player, Player):
                raise TypeError("players의 모든 원소는 Player 객체여야 한다.")

        if len(set(player_tuple)) != len(player_tuple):
            raise InvalidInputException("동일한 플레이어 객체를 중복 등록할 수 없다.")

        NameValidator.validate([player.name for player in player_tuple])

        self._mode: GameMode = mode
        self._players: tuple[Player, ...] = player_tuple
        self._rng: _random.Random = rng if rng is not None else _random.Random()
        self._computer: Player | None = None

        if mode is GameMode.PVE:
            if player_tuple[0].name == Player.COMPUTER_NAME:
                raise InvalidInputException(
                    f"PvE 모드에서는 '{Player.COMPUTER_NAME}' 이름을 사용할 수 없다."
                )
            if computer is None:
                self._computer = Player.computer(SecretNumber.random(self._rng))
            else:
                if not isinstance(computer, Player) or not computer.is_computer:
                    raise TypeError("computer는 컴퓨터 Player 객체여야 한다.")
                self._computer = computer
        elif computer is not None:
            raise ValueError("PvP 모드에서는 별도의 컴퓨터 상대를 지정할 수 없다.")

        self._phase: GamePhase = GamePhase.SETUP
        self._turn_order: tuple[Player, ...] = ()
        self._turn_index: int = -1
        self._attempts: int = 0
        self._winner: Player | None = None
        self._answer: SecretNumber | None = None
        self._listeners: list[GameListener] = []

    @property
    def mode(self) -> GameMode:
        """현재 게임 모드를 반환한다."""
        return self._mode

    @property
    def phase(self) -> GamePhase:
        """현재 세션 진행 단계를 반환한다."""
        return self._phase

    @property
    def players(self) -> tuple[Player, ...]:
        """참가자 목록을 반환한다. PvE 모드에서는 컴퓨터를 제외한 유저만 포함한다."""
        return self._players

    @property
    def computer(self) -> Player | None:
        """PvE 모드의 컴퓨터 상대를 반환한다. PvP 모드에서는 None이다."""
        return self._computer

    @property
    def turn_order(self) -> tuple[Player, ...]:
        """확정된 랜덤 턴 순서를 반환한다."""
        return self._turn_order

    @property
    def current_player(self) -> Player | None:
        """현재 턴을 가진 플레이어를 반환한다. 진행 중이 아니면 None이다."""
        if self._phase is not GamePhase.PLAYING or not self._turn_order:
            return None
        return self._turn_order[self._turn_index]

    @property
    def alive_players(self) -> list[Player]:
        """현재 생존해 있는 참가자 목록을 반환한다."""
        source = self._turn_order if self._turn_order else self._players
        return [player for player in source if player.alive]

    @property
    def eliminated_players(self) -> list[Player]:
        """현재 탈락한 참가자 목록을 반환한다."""
        source = self._turn_order if self._turn_order else self._players
        return [player for player in source if not player.alive]

    @property
    def attempts(self) -> int:
        """현재까지 소모된 유효 시도 횟수를 반환한다."""
        return self._attempts

    @property
    def remaining_attempts(self) -> int | None:
        """PvE 모드에서 남은 시도 횟수를 반환한다. PvP 모드에서는 None이다."""
        if self._mode is not GameMode.PVE:
            return None
        return GameRules.PVE_MAX_ATTEMPTS - self._attempts

    @property
    def winner(self) -> Player | None:
        """종료된 게임의 승자를 반환한다. 무효 또는 PvE 실패 시 None이다."""
        return self._winner

    @property
    def answer(self) -> SecretNumber | None:
        """PvE 실패 시 공개할 컴퓨터의 정답을 반환한다."""
        return self._answer

    @property
    def is_finished(self) -> bool:
        """정상 종료 여부를 반환한다."""
        return self._phase is GamePhase.FINISHED

    @property
    def is_aborted(self) -> bool:
        """무효 종료 여부를 반환한다."""
        return self._phase is GamePhase.ABORTED

    def add_listener(self, listener: GameListener) -> None:
        """게임 상태 변화 이벤트를 수신할 리스너를 등록한다."""
        if not isinstance(listener, GameListener):
            raise TypeError("listener는 GameListener 구현체여야 한다.")
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: GameListener) -> None:
        """등록된 리스너를 제거한다."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    def set_secret(self, player: Player, raw_input: str | SecretNumber) -> SecretNumber:
        """SETUP 단계에서 지정된 플레이어의 비밀 숫자를 검증·설정한다."""
        if self._phase is not GamePhase.SETUP:
            raise RuntimeError("비밀 숫자 설정 단계에서만 설정할 수 있다.")

        is_valid_owner = player in self._players or (
            self._computer is not None and player is self._computer
        )
        if not is_valid_owner:
            raise ValueError("세션에 속하지 않은 참가자이다.")

        secret = (
            raw_input
            if isinstance(raw_input, SecretNumber)
            else SecretNumber.parse(raw_input)
        )
        player.set_secret(secret)
        return secret

    def is_all_secrets_set(self) -> bool:
        """게임 시작에 필요한 모든 비밀 숫자가 설정되었는지 반환한다."""
        if self._mode is GameMode.PVE:
            return self._computer is not None and self._computer.has_secret
        return all(player.has_secret for player in self._players)

    def start_turns(self) -> Player:
        """턴 순서를 무작위로 배정하고 PLAYING 단계로 전환한다."""
        if self._phase is not GamePhase.SETUP:
            raise RuntimeError("SETUP 단계에서만 게임을 시작할 수 있다.")
        if not self.is_all_secrets_set():
            raise RuntimeError("모든 비밀 숫자가 설정되어야 게임을 시작할 수 있다.")

        order = list(self._players)
        self._rng.shuffle(order)
        self._turn_order = tuple(order)
        self._turn_index = 0
        self._phase = GamePhase.PLAYING

        first_player = self._turn_order[0]
        for listener in tuple(self._listeners):
            listener.on_turn_order_decided(self._turn_order)
        for listener in tuple(self._listeners):
            listener.on_turn_started(first_player)

        return first_player

    def get_targets(self, attacker: Player) -> list[Player]:
        """현재 공격자가 지목할 수 있는 유효한 상대 목록을 반환한다."""
        if attacker not in self._players:
            raise ValueError("세션에 속하지 않은 참가자이다.")

        if self._mode is GameMode.PVE:
            if self._computer is not None and self._computer.alive:
                return [self._computer]
            return []

        return [
            player
            for player in self._players
            if player.alive and player is not attacker
        ]

    def guess(self, attacker: Player, target: Player, raw_input: str) -> GuessResult:
        """추측 숫자를 검증·판정하고 모드 규칙에 따라 턴과 게임 상태를 갱신한다.

        입력 형식이 잘못되면 InvalidInputException을 발생시키며 턴과 시도 횟수는 유지한다.
        """
        if self._phase is not GamePhase.PLAYING:
            raise RuntimeError("진행 중인 게임에서만 추측할 수 있다.")
        if attacker is not self.current_player:
            raise ValueError("현재 턴의 참가자만 추측할 수 있다.")
        if target not in self.get_targets(attacker):
            raise ValueError("유효하지 않은 공격 대상이다.")
        if target.secret is None:
            raise RuntimeError("상대의 비밀 숫자가 설정되지 않았다.")

        guess_number = SecretNumber.parse(raw_input)
        result = target.secret.judge(guess_number)

        if self._mode is GameMode.PVE:
            self._handle_pve_guess(attacker, target, guess_number, result)
        elif self._mode is GameMode.DUEL:
            self._handle_duel_guess(attacker, target, guess_number, result)
        else:
            self._handle_multi_guess(attacker, target, guess_number, result)

        return result

    def give_up(self, player: Player, reason: str = REASON_GIVE_UP) -> None:
        """기권 또는 시간 초과로 현재 턴 플레이어를 처리한다.

        PvE는 실패, 1:1 PvP는 상대 승리, 다인 PvP는 본인 탈락 후 생존자 1명 시 우승으로 처리한다.
        """
        if self._phase is not GamePhase.PLAYING:
            raise RuntimeError("진행 중인 게임에서만 기권 처리할 수 있다.")
        if player not in self._players:
            raise ValueError("세션에 속하지 않은 참가자이다.")
        if player is not self.current_player:
            raise ValueError("현재 턴의 참가자만 기권 또는 시간 초과 처리할 수 있다.")

        trimmed_reason = reason.strip() if isinstance(reason, str) else ""
        if not trimmed_reason:
            raise ValueError("기권 사유는 비워 둘 수 없다.")

        if self._mode is GameMode.PVE:
            for listener in tuple(self._listeners):
                listener.on_gave_up(player, trimmed_reason)
            answer = self._computer.secret if self._computer is not None else None
            self._finish(winner=None, answer=answer)
            return

        player.eliminate()
        for listener in tuple(self._listeners):
            listener.on_gave_up(player, trimmed_reason)

        alive = self.alive_players
        if len(alive) == 1:
            self._finish(winner=alive[0], answer=None)
        else:
            self._advance_turn()

    def abort(self) -> None:
        """세션을 무효(ABORTED) 처리한다. 이미 종료 또는 무효 상태면 아무 작업도 수행하지 않는다."""
        if self._phase in (GamePhase.FINISHED, GamePhase.ABORTED):
            return

        self._phase = GamePhase.ABORTED
        self._winner = None
        self._answer = None
        for listener in tuple(self._listeners):
            listener.on_aborted()

    def _handle_pve_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        self._attempts += 1
        remaining = self.remaining_attempts
        for listener in tuple(self._listeners):
            listener.on_guess_judged(attacker, target, guess_number, result, remaining)

        if result.is_correct:
            self._finish(winner=attacker, answer=None)
        elif self._attempts >= GameRules.PVE_MAX_ATTEMPTS:
            self._finish(winner=None, answer=target.secret)
        else:
            for listener in tuple(self._listeners):
                listener.on_turn_started(attacker)

    def _handle_duel_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        for listener in tuple(self._listeners):
            listener.on_guess_judged(attacker, target, guess_number, result, None)

        if result.is_correct:
            target.eliminate()
            self._finish(winner=attacker, answer=None)
        else:
            self._advance_turn()

    def _handle_multi_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        for listener in tuple(self._listeners):
            listener.on_guess_judged(attacker, target, guess_number, result, None)

        if result.is_correct:
            target.eliminate()
            for listener in tuple(self._listeners):
                listener.on_eliminated(target)

            alive = self.alive_players
            if len(alive) == 1:
                self._finish(winner=alive[0], answer=None)
            else:
                self._advance_turn()
        else:
            self._advance_turn()

    def _advance_turn(self) -> None:
        total = len(self._turn_order)
        for _ in range(total):
            self._turn_index = (self._turn_index + 1) % total
            candidate = self._turn_order[self._turn_index]
            if candidate.alive:
                for listener in tuple(self._listeners):
                    listener.on_turn_started(candidate)
                return
        raise RuntimeError("다음 턴을 진행할 생존 참가자가 없다.")

    def _finish(self, winner: Player | None, answer: SecretNumber | None) -> None:
        self._phase = GamePhase.FINISHED
        self._winner = winner
        self._answer = answer
        for listener in tuple(self._listeners):
            listener.on_finished(winner, answer)