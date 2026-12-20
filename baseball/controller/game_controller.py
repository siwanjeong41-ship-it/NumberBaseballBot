"""Discord 채널 한 곳에서 진행되는 숫자야구 게임을 제어하는 모듈.

로비 모집, 비밀 숫자 설정, 턴 진행, 제한 시간 처리를 맡는다. Discord 라이브러리를
직접 쓰지 않으므로 봇 없이도 테스트할 수 있다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
import logging
import random
from typing import Final

from baseball.controller.turn_timer import TurnTimer
from baseball.model.enums import GameMode
from baseball.model.guess_result import GuessResult
from baseball.model.listener import GameListener
from baseball.model.player import Player
from baseball.model.rules import GameRules
from baseball.model.secret_number import SecretNumber
from baseball.model.session import GameSession, create_session
from baseball.stats.recorder import ResultWriter, StatsRecorder

# 비밀 숫자 설정 단계의 제한 시간(초). 이 안에 모두 입력하지 않으면 무효 처리한다.
SETUP_TIMEOUT_SECONDS: Final[int] = 180
# 한 게임에서 보관하는 기록 줄 수. 화면에는 이 중 최근 기록이 표시된다.
MAX_LOG_LINES: Final[int] = 200
# NameValidator의 이름 길이 제한(1~10자)과 같은 값이다.
_MAX_NAME_LENGTH: Final[int] = 10

_logger = logging.getLogger(__name__)


class ControllerStage(Enum):
    """Discord 화면이 참조하는 게임 진행 단계."""

    LOBBY = "LOBBY"        # 참가자 모집 단계
    SETUP = "SETUP"        # 비밀 숫자 설정 단계
    PLAYING = "PLAYING"    # 턴 진행 단계
    FINISHED = "FINISHED"  # 정상 종료 상태
    ABORTED = "ABORTED"    # 취소 또는 무효 종료 상태


@dataclass(frozen=True, slots=True)
class PlayerInfo:
    """비밀 숫자를 제외한 화면 표시용 참가자 정보."""

    user_id: int
    name: str
    is_computer: bool
    alive: bool
    has_secret: bool


@dataclass(frozen=True, slots=True)
class GameSnapshot:
    """화면을 그리는 데 필요한 값만 담은 불변 상태 객체."""

    channel_id: int
    stage: ControllerStage
    mode: GameMode
    host_id: int
    players: tuple[PlayerInfo, ...]
    turn_order: tuple[PlayerInfo, ...]
    current_player: PlayerInfo | None
    alive_players: tuple[PlayerInfo, ...]
    eliminated_players: tuple[PlayerInfo, ...]
    valid_targets: tuple[PlayerInfo, ...]
    attempts: int
    remaining_attempts: int | None
    deadline_unix: int | None
    logs: tuple[str, ...]
    winner: PlayerInfo | None
    answer: str | None
    event_message: str
    stats_save_error: str | None

    @property
    def secret_ready_ids(self) -> frozenset[int]:
        """비밀 숫자 설정을 마친 참가자의 사용자 ID 집합을 반환한다."""
        return frozenset(player.user_id for player in self.players if player.has_secret)


SnapshotHandler = Callable[[GameSnapshot], Awaitable[None]]


class GameController(GameListener):
    """채널 한 곳의 게임을 로비부터 종료까지 제어한다.

    버튼 입력과 시간 초과가 동시에 들어와도 asyncio.Lock으로 하나씩 처리한다.
    세션(GameSession)이 알리는 이벤트를 받아 기록과 타이머를 갱신하므로 GameListener를 구현한다.
    """

    def __init__(
        self,
        channel_id: int,
        mode: GameMode,
        host_id: int,
        host_name: str,
        stats_repository: ResultWriter,
        *,
        rng: random.Random | None = None,
        turn_seconds: float = GameRules.TURN_SECONDS,
        setup_seconds: float = SETUP_TIMEOUT_SECONDS,
    ) -> None:
        """방장 한 명이 들어 있는 로비 상태로 시작한다."""
        if not isinstance(mode, GameMode):
            raise TypeError("mode는 GameMode 열거형이어야 한다.")

        self._channel_id: int = channel_id
        self._mode: GameMode = mode
        self._host_id: int = host_id
        self._repository: ResultWriter = stats_repository
        self._rng: random.Random = rng if rng is not None else random.Random()
        self._turn_seconds: float = turn_seconds
        self._setup_seconds: float = setup_seconds

        self._stage: ControllerStage = ControllerStage.LOBBY
        self._lobby_players: list[Player] = []
        self._session: GameSession | None = None
        self._recorder: StatsRecorder | None = None
        self._logs: list[str] = []
        self._event_message: str = "참가자를 모은 뒤 방장이 게임을 시작한다."

        self._lock: asyncio.Lock = asyncio.Lock()
        self._turn_timer: TurnTimer = TurnTimer(self._on_turn_timeout)
        self._setup_timer: TurnTimer = TurnTimer(self._on_setup_timeout)

        self._snapshot_handler: SnapshotHandler | None = None
        self._publish_task: asyncio.Task[None] | None = None
        self._publish_pending: bool = False

        self._lobby_players.append(
            Player(self._make_player_name(host_name), user_id=host_id)
        )

    # ------------------------------------------------------------------
    # 상태 조회
    # ------------------------------------------------------------------

    @property
    def channel_id(self) -> int:
        """게임이 열린 채널 ID를 반환한다."""
        return self._channel_id

    @property
    def mode(self) -> GameMode:
        """게임 모드를 반환한다."""
        return self._mode

    @property
    def stage(self) -> ControllerStage:
        """현재 진행 단계를 반환한다."""
        return self._stage

    @property
    def is_active(self) -> bool:
        """게임이 아직 끝나지 않았는지 반환한다."""
        return self._stage not in (ControllerStage.FINISHED, ControllerStage.ABORTED)

    @property
    def snapshot(self) -> GameSnapshot:
        """지금 상태를 화면 표시용 불변 객체로 만들어 반환한다."""
        session = self._session
        if session is None:
            players = tuple(self._to_info(player) for player in self._lobby_players)
            turn_order: tuple[PlayerInfo, ...] = ()
            current: PlayerInfo | None = None
            alive = players
            eliminated: tuple[PlayerInfo, ...] = ()
            targets: tuple[PlayerInfo, ...] = ()
            attempts = 0
            remaining: int | None = None
            winner: PlayerInfo | None = None
            answer: str | None = None
        else:
            current_player = session.current_player
            players = tuple(self._to_info(player) for player in session.players)
            turn_order = tuple(self._to_info(player) for player in session.turn_order)
            current = self._to_info(current_player) if current_player is not None else None
            alive = tuple(self._to_info(player) for player in session.alive_players)
            eliminated = tuple(self._to_info(player) for player in session.eliminated_players)
            targets = (
                tuple(self._to_info(player) for player in session.get_targets(current_player))
                if current_player is not None
                else ()
            )
            attempts = session.attempts
            remaining = session.remaining_attempts
            winner = self._to_info(session.winner) if session.winner is not None else None
            answer = str(session.answer) if session.answer is not None else None

        if self._stage is ControllerStage.PLAYING:
            deadline = self._turn_timer.deadline_unix
        elif self._stage is ControllerStage.SETUP:
            deadline = self._setup_timer.deadline_unix
        else:
            deadline = None

        save_error = self._recorder.error if self._recorder is not None else None
        return GameSnapshot(
            channel_id=self._channel_id,
            stage=self._stage,
            mode=self._mode,
            host_id=self._host_id,
            players=players,
            turn_order=turn_order,
            current_player=current,
            alive_players=alive,
            eliminated_players=eliminated,
            valid_targets=targets,
            attempts=attempts,
            remaining_attempts=remaining,
            deadline_unix=deadline,
            logs=tuple(self._logs),
            winner=winner,
            answer=answer,
            event_message=self._event_message,
            stats_save_error=str(save_error) if save_error is not None else None,
        )

    def can_start_lobby(self) -> bool:
        """로비 인원이 게임을 시작할 수 있는 범위인지 반환한다."""
        return (
            self._stage is ControllerStage.LOBBY
            and self._mode.is_valid_player_count(len(self._lobby_players))
        )

    # ------------------------------------------------------------------
    # 화면 갱신 알림
    # ------------------------------------------------------------------

    def set_snapshot_handler(self, handler: SnapshotHandler | None) -> None:
        """상태가 바뀔 때마다 호출할 화면 갱신 함수를 등록한다."""
        self._snapshot_handler = handler

    async def wait_published(self, timeout: float | None = None) -> None:
        """예약된 화면 갱신이 끝날 때까지 기다린다. 봇 종료 처리와 테스트에서 쓴다."""
        task = self._publish_task
        if task is not None and not task.done():
            await asyncio.wait({task}, timeout=timeout)

    def _publish(self) -> None:
        """화면 갱신을 예약한다.

        갱신이 끝나기를 기다리지 않으므로 버튼·입력창 응답이 먼저 나간다.
        갱신 중에 상태가 또 바뀌면 마지막 상태로 한 번 더 그린다.
        """
        if self._snapshot_handler is None:
            return
        self._publish_pending = True
        if self._publish_task is None or self._publish_task.done():
            self._publish_task = asyncio.create_task(self._run_publish())

    async def _run_publish(self) -> None:
        while self._publish_pending:
            self._publish_pending = False
            handler = self._snapshot_handler
            if handler is None:
                return
            try:
                await handler(self.snapshot)
            except Exception:
                # 화면 갱신 실패가 게임 진행을 멈추지 않도록 기록만 남긴다.
                _logger.exception("게임 화면을 갱신하지 못했다. (채널 %s)", self._channel_id)

    # ------------------------------------------------------------------
    # 로비
    # ------------------------------------------------------------------

    async def join_lobby(self, user_id: int, display_name: str) -> GameSnapshot:
        """로비에 참가자를 추가한다."""
        async with self._lock:
            self._require_stage(ControllerStage.LOBBY, "참가할")
            if self._mode is GameMode.PVE:
                raise RuntimeError("PvE 모드는 방을 만든 사람 혼자 진행한다.")
            if self._find_player(user_id) is not None:
                raise ValueError("이미 참가한 로비이다.")
            if len(self._lobby_players) >= self._mode.max_players:
                raise RuntimeError("로비 인원이 가득 찼다.")

            player = Player(self._make_player_name(display_name), user_id=user_id)
            self._lobby_players.append(player)
            self._event_message = f"{player.name}님이 참가했다."
            self._publish()
            return self.snapshot

    async def leave_lobby(self, user_id: int) -> GameSnapshot:
        """로비에서 나간다. 방장이 나가면 로비를 취소한다."""
        async with self._lock:
            self._require_stage(ControllerStage.LOBBY, "나갈")
            player = self._find_player(user_id)
            if player is None:
                raise ValueError("참가하지 않은 로비이다.")

            if user_id == self._host_id:
                self._abort("방장이 나가서 로비가 취소되었다.")
            else:
                self._lobby_players.remove(player)
                self._event_message = f"{player.name}님이 나갔다."
            self._publish()
            return self.snapshot

    async def start_game(self, user_id: int) -> GameSnapshot:
        """방장의 요청으로 게임을 시작한다.

        PvE는 곧바로 턴을 시작하고, PvP는 비밀 숫자 설정 단계로 넘어간다.
        인원이 맞지 않으면 InvalidInputException이 발생한다.
        """
        async with self._lock:
            self._require_stage(ControllerStage.LOBBY, "게임을 시작할")
            if user_id != self._host_id:
                raise PermissionError("방장만 게임을 시작할 수 있다.")

            session = create_session(self._mode, self._lobby_players, rng=self._rng)
            # 전적 저장 리스너를 먼저 등록해야 종료 화면에 저장 결과를 표시할 수 있다.
            self._recorder = StatsRecorder(session, self._repository)
            session.add_listener(self._recorder)
            session.add_listener(self)
            self._session = session

            if session.is_all_secrets_set():
                session.start_turns()
            else:
                self._stage = ControllerStage.SETUP
                self._setup_timer.start(self._setup_seconds)
                self._event_message = (
                    f"{self._setup_seconds:g}초 안에 모든 참가자가 비밀 숫자를 입력해야 한다."
                )
            self._publish()
            return self.snapshot

    # ------------------------------------------------------------------
    # 비밀 숫자 설정과 턴 진행
    # ------------------------------------------------------------------

    async def submit_secret(self, user_id: int, raw_input: str) -> GameSnapshot:
        """참가자의 비밀 숫자를 설정한다. 전원이 설정하면 턴을 시작한다."""
        async with self._lock:
            self._require_stage(ControllerStage.SETUP, "비밀 숫자를 설정할")
            assert self._session is not None
            player = self._find_player(user_id)
            if player is None:
                raise PermissionError("현재 게임 참가자만 비밀 숫자를 설정할 수 있다.")
            if player.has_secret:
                raise ValueError("이미 비밀 숫자를 설정했다.")

            self._session.set_secret(player, raw_input)
            self._event_message = f"{player.name}님이 비밀 숫자를 설정했다."
            if self._session.is_all_secrets_set():
                self._setup_timer.stop()
                self._session.start_turns()
            self._publish()
            return self.snapshot

    async def submit_guess(
        self,
        user_id: int,
        raw_input: str,
        *,
        target_user_id: int | None = None,
    ) -> tuple[GuessResult, GameSnapshot]:
        """현재 턴 참가자의 추측을 판정한다.

        형식이 잘못된 입력은 InvalidInputException을 발생시키고 턴과 남은 시간을 그대로 둔다.
        """
        async with self._lock:
            session, player = self._require_current_player(user_id)
            targets = session.get_targets(player)
            if target_user_id is None:
                if len(targets) != 1:
                    raise ValueError("공격할 상대를 먼저 선택해야 한다.")
                target = targets[0]
            else:
                found = next((t for t in targets if t.user_id == target_user_id), None)
                if found is None:
                    raise ValueError("유효하지 않은 공격 대상이다.")
                target = found

            result = session.guess(player, target, raw_input)
            self._publish()
            return result, self.snapshot

    async def give_up(self, user_id: int) -> GameSnapshot:
        """현재 턴 참가자를 기권 처리한다."""
        async with self._lock:
            session, player = self._require_current_player(user_id)
            session.give_up(player, GameSession.REASON_GIVE_UP)
            self._publish()
            return self.snapshot

    async def cancel_game(
        self,
        user_id: int | None = None,
        *,
        reason: str = "게임이 취소되어 무효 처리되었다.",
    ) -> GameSnapshot:
        """게임을 무효 처리한다. 무효 게임은 전적에 기록되지 않는다.

        user_id가 None이면 시스템(시간 초과, 봇 종료)의 요청으로 보고 항상 허용한다.
        사용자의 요청이면 로비는 방장만, 설정 단계는 참가자만 취소할 수 있고,
        턴이 시작된 뒤에는 취소할 수 없다.
        """
        async with self._lock:
            if not self.is_active:
                return self.snapshot

            if user_id is not None:
                if self._stage is ControllerStage.LOBBY and user_id != self._host_id:
                    raise PermissionError("방장만 로비를 취소할 수 있다.")
                if self._stage is ControllerStage.SETUP and self._find_player(user_id) is None:
                    raise PermissionError("게임 참가자만 취소할 수 있다.")
                if self._stage is ControllerStage.PLAYING:
                    raise PermissionError(
                        "진행 중인 게임은 취소할 수 없다. 자기 차례에 기권을 사용한다."
                    )

            self._abort(reason)
            self._publish()
            return self.snapshot

    # ------------------------------------------------------------------
    # 제한 시간 처리
    # ------------------------------------------------------------------

    async def _on_turn_timeout(self, token: int) -> None:
        """턴 제한 시간이 지나면 현재 턴 참가자를 시간 초과로 기권 처리한다."""
        async with self._lock:
            # 잠금을 기다리는 사이에 턴이 넘어갔거나 게임이 끝났으면 무시한다.
            if self._stage is not ControllerStage.PLAYING or not self._turn_timer.is_current(token):
                return
            assert self._session is not None
            current = self._session.current_player
            if current is None:
                return
            self._session.give_up(current, GameSession.REASON_TIMEOUT)
            self._publish()

    async def _on_setup_timeout(self, token: int) -> None:
        """설정 제한 시간 안에 전원이 입력하지 않으면 게임을 무효 처리한다."""
        async with self._lock:
            if self._stage is not ControllerStage.SETUP or not self._setup_timer.is_current(token):
                return
            self._abort("제한 시간 안에 비밀 숫자를 모두 설정하지 않아 무효 처리되었다.")
            self._publish()

    # ------------------------------------------------------------------
    # 세션 이벤트 (GameListener 구현)
    # ------------------------------------------------------------------

    def on_turn_order_decided(self, order: tuple[Player, ...]) -> None:
        """턴 순서가 정해지면 진행 단계로 바꾼다."""
        self._stage = ControllerStage.PLAYING
        if len(order) > 1:
            names = " → ".join(player.name for player in order)
            self._event_message = f"게임을 시작했다. 턴 순서: {names}"
        else:
            self._event_message = "게임을 시작했다."

    def on_turn_started(self, player: Player) -> None:
        """새 턴이 시작되면 제한 시간을 처음부터 다시 잰다.

        형식 오류 입력에서는 이 이벤트가 오지 않으므로 남은 시간이 그대로 유지된다.
        """
        self._turn_timer.start(self._turn_seconds)

    def on_guess_judged(
        self,
        attacker: Player,
        target: Player,
        guess: SecretNumber,
        result: GuessResult,
        remaining_attempts: int | None,
    ) -> None:
        """판정 결과를 게임 기록에 남긴다."""
        if remaining_attempts is not None:
            attempt_number = GameRules.PVE_MAX_ATTEMPTS - remaining_attempts
            line = f"{attempt_number:>2}회  {guess} → {result}"
        else:
            line = f"{attacker.name} → {target.name}  {guess} : {result}"
        self._add_log(line)
        self._event_message = f"{attacker.name}님의 추측 {guess} : {result}"

    def on_eliminated(self, player: Player) -> None:
        """탈락한 참가자를 기록한다."""
        self._add_log(f"[탈락] {player.name}")
        self._event_message = f"{player.name}님이 탈락했다."

    def on_gave_up(self, player: Player, reason: str) -> None:
        """기권 또는 시간 초과를 기록한다."""
        self._add_log(f"[{reason}] {player.name}")
        self._event_message = f"{player.name}님이 {reason} 처리되었다."

    def on_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        """게임이 정상 종료되면 타이머를 멈추고 결과를 남긴다."""
        self._turn_timer.stop()
        self._setup_timer.stop()
        self._stage = ControllerStage.FINISHED
        if winner is not None:
            self._event_message = f"{winner.name}님이 이겼다."
        else:
            self._event_message = f"실패했다. 정답은 {answer}이다."

    def on_aborted(self) -> None:
        """세션이 무효 처리되면 타이머를 멈춘다."""
        self._turn_timer.stop()
        self._setup_timer.stop()
        self._stage = ControllerStage.ABORTED

    # ------------------------------------------------------------------
    # 내부 도구
    # ------------------------------------------------------------------

    def _abort(self, reason: str) -> None:
        """게임을 무효 상태로 바꾼다. 세션이 만들어지기 전(로비)에도 쓸 수 있다."""
        self._turn_timer.stop()
        self._setup_timer.stop()
        if self._session is not None:
            self._session.abort()
        self._stage = ControllerStage.ABORTED
        self._event_message = reason

    def _require_stage(self, stage: ControllerStage, action: str) -> None:
        if self._stage is not stage:
            raise RuntimeError(f"지금은 {action} 수 없는 단계이다.")

    def _require_current_player(self, user_id: int) -> tuple[GameSession, Player]:
        """진행 중인 게임에서 user_id가 현재 턴 참가자인지 확인한다."""
        session = self._session
        if self._stage is not ControllerStage.PLAYING or session is None:
            raise RuntimeError("진행 중인 게임이 아니다.")
        player = self._find_player(user_id)
        if player is None:
            raise PermissionError("현재 게임 참가자가 아니다.")
        current = session.current_player
        if current is not player:
            current_name = current.name if current is not None else "다른 참가자"
            raise PermissionError(f"현재 {current_name}님의 턴이다.")
        return session, player

    def _find_player(self, user_id: int) -> Player | None:
        return next(
            (player for player in self._lobby_players if player.user_id == user_id),
            None,
        )

    def _make_player_name(self, raw_name: str) -> str:
        """Discord 표시 이름을 게임 이름 규칙(1~10자, 중복 없음)에 맞게 다듬는다.

        전적은 사용자 ID로 집계하므로, 여기서 이름이 줄거나 번호가 붙어도 전적은 갈라지지 않는다.
        """
        base = " ".join(str(raw_name).split())[:_MAX_NAME_LENGTH].strip() or "플레이어"
        taken = {player.name for player in self._lobby_players} | {Player.COMPUTER_NAME}
        name = base
        number = 2
        while name in taken:
            suffix = str(number)
            name = base[: _MAX_NAME_LENGTH - len(suffix)] + suffix
            number += 1
        return name

    def _to_info(self, player: Player) -> PlayerInfo:
        return PlayerInfo(
            user_id=player.user_id if player.user_id is not None else 0,
            name=player.name,
            is_computer=player.is_computer,
            alive=player.alive,
            has_secret=player.has_secret,
        )

    def _add_log(self, line: str) -> None:
        self._logs.append(line)
        if len(self._logs) > MAX_LOG_LINES:
            del self._logs[: len(self._logs) - MAX_LOG_LINES]


class GameRegistry:
    """채널 ID별로 진행 중인 게임을 관리한다. 한 채널에는 게임을 하나만 열 수 있다."""

    def __init__(self, stats_repository: ResultWriter) -> None:
        self._repository: ResultWriter = stats_repository
        self._controllers: dict[int, GameController] = {}

    def get_active(self, channel_id: int) -> GameController | None:
        """채널에서 진행 중인 게임을 반환한다. 없거나 이미 끝났으면 None이다."""
        controller = self._controllers.get(channel_id)
        if controller is None:
            return None
        if not controller.is_active:
            del self._controllers[channel_id]
            return None
        return controller

    def create(
        self,
        channel_id: int,
        mode: GameMode,
        host_id: int,
        host_name: str,
    ) -> GameController:
        """채널에 새 게임을 만든다. 이미 진행 중인 게임이 있으면 RuntimeError가 발생한다."""
        if self.get_active(channel_id) is not None:
            raise RuntimeError("이 채널에서 이미 게임이 진행 중이다. 끝난 뒤에 다시 시도한다.")
        controller = GameController(channel_id, mode, host_id, host_name, self._repository)
        self._controllers[channel_id] = controller
        return controller

    async def abort_all(self, reason: str) -> int:
        """진행 중인 게임을 모두 무효 처리하고 그 수를 반환한다. 봇을 끌 때 쓴다."""
        active = [c for c in self._controllers.values() if c.is_active]
        for controller in active:
            await controller.cancel_game(reason=reason)
        for controller in active:
            await controller.wait_published(timeout=5)
        self._controllers.clear()
        return len(active)
