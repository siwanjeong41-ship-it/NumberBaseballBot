"""숫자야구 게임 세션의 진행 상태와 규칙을 제어하는 엔진 모듈.

모든 모드에 공통인 진행 흐름(턴 순서, 추측 검증, 기권, 무효 처리)은 추상 클래스
GameSession에 두고, 모드마다 다른 규칙은 하위 클래스가 구현한다.

    GameSession (추상)
    ├── PveSession          컴퓨터의 숫자를 정해진 횟수 안에 맞히는 모드
    └── PvpSession (추상)   참가자끼리 서로의 숫자를 맞히는 모드의 공통 규칙
        ├── DuelSession     1:1 PvP
        └── MultiSession    다인 PvP
"""

from __future__ import annotations

from abc import ABC, abstractmethod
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


class GameSession(ABC):
    """단일 게임 세션의 공통 진행 흐름을 관리하는 추상 클래스.

    하위 클래스는 MODE 상수와 모드별 규칙 메서드
    (is_all_secrets_set, _list_targets, _apply_guess, _apply_give_up)를 구현한다.
    """

    REASON_GIVE_UP: ClassVar[str] = "기권"
    REASON_TIMEOUT: ClassVar[str] = "시간 초과"

    MODE: ClassVar[GameMode]

    def __init__(
        self,
        players: Sequence[Player],
        *,
        rng: _random.Random | None = None,
    ) -> None:
        """참가자 목록을 검증하고 SETUP 상태로 세션을 초기화한다."""
        mode = self.MODE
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

        self._players: tuple[Player, ...] = player_tuple
        self._rng: _random.Random = rng if rng is not None else _random.Random()
        self._phase: GamePhase = GamePhase.SETUP
        self._turn_order: tuple[Player, ...] = ()
        self._turn_index: int = -1
        self._attempts: int = 0
        self._winner: Player | None = None
        self._answer: SecretNumber | None = None
        self._listeners: list[GameListener] = []

    # ------------------------------------------------------------------
    # 상태 조회
    # ------------------------------------------------------------------

    @property
    def mode(self) -> GameMode:
        """현재 게임 모드를 반환한다."""
        return self.MODE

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
        return None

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
        """현재까지 소모된 유효 시도 횟수를 반환한다. 횟수 제한이 있는 PvE에서만 증가한다."""
        return self._attempts

    @property
    def remaining_attempts(self) -> int | None:
        """PvE 모드에서 남은 시도 횟수를 반환한다. PvP 모드에서는 None이다."""
        return None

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

    # ------------------------------------------------------------------
    # 리스너
    # ------------------------------------------------------------------

    def add_listener(self, listener: GameListener) -> None:
        """게임 상태 변화 이벤트를 수신할 리스너를 등록한다. 등록한 순서대로 호출된다."""
        if not isinstance(listener, GameListener):
            raise TypeError("listener는 GameListener 구현체여야 한다.")
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: GameListener) -> None:
        """등록된 리스너를 제거한다."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self, event_name: str, *args: object) -> None:
        """등록된 모든 리스너의 이벤트 메서드(on_...)를 등록 순서대로 호출한다."""
        for listener in tuple(self._listeners):
            getattr(listener, event_name)(*args)

    # ------------------------------------------------------------------
    # 공통 진행 흐름
    # ------------------------------------------------------------------

    def set_secret(self, player: Player, raw_input: str | SecretNumber) -> SecretNumber:
        """SETUP 단계에서 지정된 플레이어의 비밀 숫자를 검증·설정한다."""
        if self._phase is not GamePhase.SETUP:
            raise RuntimeError("비밀 숫자 설정 단계에서만 설정할 수 있다.")
        if not self._can_hold_secret(player):
            raise ValueError("세션에 속하지 않은 참가자이다.")

        secret = (
            raw_input
            if isinstance(raw_input, SecretNumber)
            else SecretNumber.parse(raw_input)
        )
        player.set_secret(secret)
        return secret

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
        self._notify("on_turn_order_decided", self._turn_order)
        self._notify("on_turn_started", first_player)
        return first_player

    def get_targets(self, attacker: Player) -> list[Player]:
        """현재 공격자가 지목할 수 있는 유효한 상대 목록을 반환한다."""
        if attacker not in self._players:
            raise ValueError("세션에 속하지 않은 참가자이다.")
        return self._list_targets(attacker)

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
        self._apply_guess(attacker, target, guess_number, result)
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

        self._apply_give_up(player, trimmed_reason)

    def abort(self) -> None:
        """세션을 무효(ABORTED) 처리한다. 이미 종료 또는 무효 상태면 아무 작업도 수행하지 않는다."""
        if self._phase in (GamePhase.FINISHED, GamePhase.ABORTED):
            return

        self._phase = GamePhase.ABORTED
        self._winner = None
        self._answer = None
        self._notify("on_aborted")

    # ------------------------------------------------------------------
    # 하위 클래스가 구현하는 모드별 규칙
    # ------------------------------------------------------------------

    @abstractmethod
    def is_all_secrets_set(self) -> bool:
        """게임 시작에 필요한 모든 비밀 숫자가 설정되었는지 반환한다."""

    @abstractmethod
    def _list_targets(self, attacker: Player) -> list[Player]:
        """공격자가 지목할 수 있는 상대 목록을 반환한다."""

    @abstractmethod
    def _apply_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        """판정이 끝난 추측을 모드 규칙에 따라 반영한다(승패, 탈락, 다음 턴)."""

    @abstractmethod
    def _apply_give_up(self, player: Player, reason: str) -> None:
        """기권 또는 시간 초과를 모드 규칙에 따라 반영한다."""

    def _can_hold_secret(self, player: Player) -> bool:
        """이 세션에서 비밀 숫자를 가질 수 있는 대상인지 반환한다."""
        return player in self._players

    # ------------------------------------------------------------------
    # 하위 클래스가 함께 쓰는 도구
    # ------------------------------------------------------------------

    def _advance_turn(self) -> None:
        """다음 생존 참가자에게 턴을 넘긴다."""
        total = len(self._turn_order)
        for _ in range(total):
            self._turn_index = (self._turn_index + 1) % total
            candidate = self._turn_order[self._turn_index]
            if candidate.alive:
                self._notify("on_turn_started", candidate)
                return
        raise RuntimeError("다음 턴을 진행할 생존 참가자가 없다.")

    def _finish(self, winner: Player | None, answer: SecretNumber | None) -> None:
        """게임을 정상 종료 상태로 바꾸고 결과를 알린다."""
        self._phase = GamePhase.FINISHED
        self._winner = winner
        self._answer = answer
        self._notify("on_finished", winner, answer)


class PveSession(GameSession):
    """유저 1명이 컴퓨터의 비밀 숫자를 제한 횟수 안에 맞히는 모드."""

    MODE: ClassVar[GameMode] = GameMode.PVE

    def __init__(
        self,
        players: Sequence[Player],
        *,
        rng: _random.Random | None = None,
        computer: Player | None = None,
    ) -> None:
        """유저를 검증하고 컴퓨터 상대를 준비한다. computer를 생략하면 난수로 만든다."""
        super().__init__(players, rng=rng)

        if self._players[0].name == Player.COMPUTER_NAME:
            raise InvalidInputException(
                f"PvE 모드에서는 '{Player.COMPUTER_NAME}' 이름을 사용할 수 없다."
            )

        if computer is None:
            computer = Player.computer(SecretNumber.random(self._rng))
        elif not isinstance(computer, Player) or not computer.is_computer:
            raise TypeError("computer는 컴퓨터 Player 객체여야 한다.")
        self._computer: Player = computer

    @property
    def computer(self) -> Player | None:
        """컴퓨터 상대를 반환한다."""
        return self._computer

    @property
    def remaining_attempts(self) -> int | None:
        """남은 시도 횟수를 반환한다."""
        return GameRules.PVE_MAX_ATTEMPTS - self._attempts

    def is_all_secrets_set(self) -> bool:
        """컴퓨터의 비밀 숫자가 준비되었는지 반환한다. 유저는 숫자를 정하지 않는다."""
        return self._computer.has_secret

    def _can_hold_secret(self, player: Player) -> bool:
        return player is self._computer or super()._can_hold_secret(player)

    def _list_targets(self, attacker: Player) -> list[Player]:
        return [self._computer] if self._computer.alive else []

    def _apply_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        self._attempts += 1
        self._notify(
            "on_guess_judged",
            attacker,
            target,
            guess_number,
            result,
            self.remaining_attempts,
        )

        if result.is_correct:
            self._finish(winner=attacker, answer=None)
        elif self._attempts >= GameRules.PVE_MAX_ATTEMPTS:
            self._finish(winner=None, answer=target.secret)
        else:
            self._notify("on_turn_started", attacker)

    def _apply_give_up(self, player: Player, reason: str) -> None:
        self._notify("on_gave_up", player, reason)
        self._finish(winner=None, answer=self._computer.secret)


class PvpSession(GameSession):
    """참가자끼리 서로의 비밀 숫자를 맞히는 모드의 공통 규칙을 담은 추상 클래스.

    숫자를 맞히면 상대가 탈락하고, 생존자가 1명 남으면 그 사람이 승리한다.
    """

    def is_all_secrets_set(self) -> bool:
        """모든 참가자가 비밀 숫자를 정했는지 반환한다."""
        return all(player.has_secret for player in self._players)

    def _list_targets(self, attacker: Player) -> list[Player]:
        return [
            player
            for player in self._players
            if player.alive and player is not attacker
        ]

    def _apply_guess(
        self,
        attacker: Player,
        target: Player,
        guess_number: SecretNumber,
        result: GuessResult,
    ) -> None:
        self._notify("on_guess_judged", attacker, target, guess_number, result, None)

        if not result.is_correct:
            self._advance_turn()
            return

        target.eliminate()
        self._announce_elimination(target)
        self._finish_or_advance()

    def _apply_give_up(self, player: Player, reason: str) -> None:
        player.eliminate()
        self._notify("on_gave_up", player, reason)
        self._finish_or_advance()

    def _finish_or_advance(self) -> None:
        """생존자가 1명이면 그 참가자의 승리로 끝내고, 아니면 다음 턴으로 넘긴다."""
        alive = self.alive_players
        if len(alive) == 1:
            self._finish(winner=alive[0], answer=None)
        else:
            self._advance_turn()

    @abstractmethod
    def _announce_elimination(self, target: Player) -> None:
        """숫자를 맞혀 상대가 탈락했을 때의 알림 방식을 정한다."""


class DuelSession(PvpSession):
    """2명이 번갈아 상대의 숫자를 맞히는 1:1 PvP 모드."""

    MODE: ClassVar[GameMode] = GameMode.DUEL

    def _announce_elimination(self, target: Player) -> None:
        """1:1에서는 탈락이 곧 게임 종료이므로 탈락을 따로 알리지 않는다."""


class MultiSession(PvpSession):
    """3~5명이 상대를 지목해 탈락시키고 마지막 1명이 우승하는 다인 PvP 모드."""

    MODE: ClassVar[GameMode] = GameMode.MULTI

    def _announce_elimination(self, target: Player) -> None:
        """탈락한 참가자를 알린다. 게임은 생존자가 1명 남을 때까지 이어진다."""
        self._notify("on_eliminated", target)


def create_session(
    mode: GameMode,
    players: Sequence[Player],
    *,
    rng: _random.Random | None = None,
    computer: Player | None = None,
) -> GameSession:
    """게임 모드에 맞는 세션 객체를 만들어 반환한다."""
    if not isinstance(mode, GameMode):
        raise TypeError("mode는 GameMode 열거형이어야 한다.")

    if mode is GameMode.PVE:
        return PveSession(players, rng=rng, computer=computer)

    if computer is not None:
        raise ValueError("PvP 모드에서는 별도의 컴퓨터 상대를 지정할 수 없다.")
    if mode is GameMode.DUEL:
        return DuelSession(players, rng=rng)
    return MultiSession(players, rng=rng)
