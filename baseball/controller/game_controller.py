"""Discord 채널별 게임 세션 제어 및 다중 세션 관리자 모듈."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import Enum
import random as _random
from typing import Any, Protocol

from baseball.controller.turn_timer import TurnTimer
from baseball.model.enums import GameMode, GamePhase
from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.listener import GameListener
from baseball.model.player import Player
from baseball.model.rules import GameRules
from baseball.model.secret_number import SecretNumber
from baseball.model.session import GameSession, create_session


class StatsRepositoryProtocol(Protocol):
    """전적 저장소가 제공해야 하는 최소 인터페이스 정의."""

    def record_result(
        self,
        mode: GameMode,
        players: Sequence[Player],
        winner: Player | None,
    ) -> Any:
        """종료된 게임의 전적을 저장한다."""


class ControllerStage(Enum):
    """Discord UI가 참조하는 컨트롤러 상위 진행 단계 열거형."""

    LOBBY = "LOBBY"        # 참가자 모집 단계
    SETUP = "SETUP"        # 비밀 숫자 은닉 설정 단계
    PLAYING = "PLAYING"    # 턴 진행 단계
    FINISHED = "FINISHED"  # 정상 종료 상태
    ABORTED = "ABORTED"    # 취소 또는 무효 종료 상태


@dataclass(frozen=True, slots=True)
class PlayerInfo:
    """비밀 숫자를 제외한 화면 표시용 불변 참가자 정보 객체."""

    user_id: int
    name: str
    is_computer: bool
    alive: bool
    has_secret: bool


@dataclass(frozen=True, slots=True)
class GameSnapshot:
    """Discord Embed 및 UI 갱신에 전달하는 불변 상태 스냅샷 객체."""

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
    def is_active(self) -> bool:
        """로비·설정·진행 중인 활성 게임 여부를 반환한다."""
        return self.stage in (
            ControllerStage.LOBBY,
            ControllerStage.SETUP,
            ControllerStage.PLAYING,
        )

    @property
    def secret_ready_ids(self) -> frozenset[int]:
        """비밀 숫자 설정을 마친 참가자 ID 집합을 반환한다."""
        return frozenset(p.user_id for p in self.players if p.has_secret)


SnapshotCallback = Callable[[GameSnapshot], Awaitable[None]]


def _sanitize_player_name(
    raw_name: str,
    existing_names: set[str],
    *,
    mode: GameMode,
) -> str:
    """Discord 닉네임을 게임 규칙(1~10자, 중복 금지, PvE 예약어 금지)에 맞게 보정한다."""
    base = raw_name.strip() if isinstance(raw_name, str) else ""
    if not base:
        base = "플레이어"

    if mode is GameMode.PVE and base == Player.COMPUTER_NAME:
        base = "도전자"

    candidate = base[: GameRules.NAME_MAX_LENGTH]
    if candidate not in existing_names and not (
        mode is GameMode.PVE and candidate == Player.COMPUTER_NAME
    ):
        return candidate

    index = 2
    while True:
        suffix = str(index)
        prefix_len = max(1, GameRules.NAME_MAX_LENGTH - len(suffix))
        candidate = f"{base[:prefix_len]}{suffix}"
        if candidate not in existing_names and not (
            mode is GameMode.PVE and candidate == Player.COMPUTER_NAME
        ):
            return candidate
        index += 1


class _SessionEventBridge(GameListener):
    """GameSession의 동기 콜백을 수신해 GameController 상태와 로그를 갱신하는 브리지 클래스."""

    def __init__(self, controller: GameController) -> None:
        self._controller = controller

    def on_turn_order_decided(self, order: tuple[Player, ...]) -> None:
        names = " → ".join(player.name for player in order)
        self._controller._append_log(f"[시스템] 턴 순서: {names}")

    def on_turn_started(self, player: Player) -> None:
        self._controller._on_session_turn_started(player)

    def on_guess_judged(
        self,
        attacker: Player,
        target: Player,
        guess: SecretNumber,
        result: GuessResult,
        remaining_attempts: int | None,
    ) -> None:
        if remaining_attempts is not None:
            message = (
                f"{attacker.name} → {guess} : {result} "
                f"(남은 횟수 {remaining_attempts}/{GameRules.PVE_MAX_ATTEMPTS})"
            )
        else:
            message = f"{attacker.name} → {target.name} : {guess} → {result}"
        self._controller._append_log(message)
        self._controller._event_message = message

    def on_eliminated(self, player: Player) -> None:
        message = f"[탈락] {player.name}님이 탈락했다."
        self._controller._append_log(message)
        self._controller._event_message = message

    def on_gave_up(self, player: Player, reason: str) -> None:
        message = f"[{reason}] {player.name}님이 {reason} 처리되었다."
        self._controller._append_log(message)
        self._controller._event_message = message

    def on_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        self._controller._on_session_finished(winner, answer)

    def on_aborted(self) -> None:
        self._controller._on_session_aborted()


class GameController:
    """단일 Discord 채널의 로비, 비밀 숫자 설정, 턴 타이머, AI 응수, 전적 저장을 제어한다."""

    MAX_LOG_LINES: int = 20

    def __init__(
        self,
        channel_id: int,
        mode: GameMode,
        host_id: int,
        host_name: str,
        stats_repository: StatsRepositoryProtocol,
        *,
        on_state_change: SnapshotCallback | None = None,
        turn_seconds: float = GameRules.TURN_SECONDS,
        ai_delay_seconds: float = 1.0,
        rng: _random.Random | None = None,
    ) -> None:
        """채널 ID, 게임 모드, 방장 정보, 전적 저장소로 컨트롤러를 초기화한다."""
        if not isinstance(mode, GameMode):
            raise TypeError("mode는 GameMode 열거형이어야 한다.")
        if ai_delay_seconds < 0:
            raise ValueError("ai_delay_seconds는 0 이상이어야 한다.")

        self._channel_id: int = channel_id
        self._mode: GameMode = mode
        self._host_id: int = host_id
        self._stats_repository: StatsRepositoryProtocol = stats_repository
        self._on_state_change: SnapshotCallback | None = on_state_change
        self._ai_delay_seconds: float = float(ai_delay_seconds)
        self._rng: _random.Random = rng if rng is not None else _random.Random()

        self._lock: asyncio.Lock = asyncio.Lock()
        self._stage: ControllerStage = ControllerStage.LOBBY
        self._lobby_players: list[Player] = []
        self._session: GameSession | None = None
        self._bridge: _SessionEventBridge = _SessionEventBridge(self)
        self._timer: TurnTimer = TurnTimer(
            on_timeout=self._handle_timeout,
            duration=turn_seconds,
        )
        self._turn_seq: int = 0
        self._active_timer_token: int | None = None
        self._ai_task: asyncio.Task[None] | None = None
        self._ai_guess_history: dict[tuple[int, int], set[str]] = {}
        self._next_ai_id: int = -1
        self._logs: deque[str] = deque(maxlen=self.MAX_LOG_LINES)
        self._event_message: str = f"{mode.display_name} 로비가 생성되었다."
        self._stats_save_error: str | None = None
        self._pending_ai_player: Player | None = None

        safe_host = _sanitize_player_name(host_name, set(), mode=mode)
        self._lobby_players.append(Player(name=safe_host, user_id=host_id))

    @property
    def channel_id(self) -> int:
        """컨트롤러가 담당하는 채널 ID를 반환한다."""
        return self._channel_id

    @property
    def mode(self) -> GameMode:
        """현재 게임 모드를 반환한다."""
        return self._mode

    @property
    def host_id(self) -> int:
        """게임을 생성한 방장 유저 ID를 반환한다."""
        return self._host_id

    @property
    def stage(self) -> ControllerStage:
        """현재 컨트롤러 진행 단계를 반환한다."""
        return self._stage

    @property
    def is_active(self) -> bool:
        """게임이 종료·무효 상태가 아닌 활성 상태인지 반환한다."""
        return self._stage in (
            ControllerStage.LOBBY,
            ControllerStage.SETUP,
            ControllerStage.PLAYING,
        )

    @property
    def snapshot(self) -> GameSnapshot:
        """비밀 숫자를 제외한 현재 상태 스냅샷을 생성해 반환한다."""
        if self._session is None:
            players = tuple(self._to_player_info(p) for p in self._lobby_players)
            return GameSnapshot(
                channel_id=self._channel_id,
                stage=self._stage,
                mode=self._mode,
                host_id=self._host_id,
                players=players,
                turn_order=(),
                current_player=None,
                alive_players=players,
                eliminated_players=(),
                valid_targets=(),
                attempts=0,
                remaining_attempts=(
                    GameRules.PVE_MAX_ATTEMPTS if self._mode is GameMode.PVE else None
                ),
                deadline_unix=None,
                logs=tuple(self._logs),
                winner=None,
                answer=None,
                event_message=self._event_message,
                stats_save_error=self._stats_save_error,
            )

        session = self._session
        current = session.current_player
        valid_targets = (
            tuple(self._to_player_info(t) for t in session.get_targets(current))
            if current is not None and session.phase is GamePhase.PLAYING
            else ()
        )
        winner = self._to_player_info(session.winner) if session.winner is not None else None
        answer = str(session.answer) if session.answer is not None else None

        return GameSnapshot(
            channel_id=self._channel_id,
            stage=self._stage,
            mode=self._mode,
            host_id=self._host_id,
            players=tuple(self._to_player_info(p) for p in session.players),
            turn_order=tuple(self._to_player_info(p) for p in session.turn_order),
            current_player=self._to_player_info(current) if current is not None else None,
            alive_players=tuple(self._to_player_info(p) for p in session.alive_players),
            eliminated_players=tuple(
                self._to_player_info(p) for p in session.eliminated_players
            ),
            valid_targets=valid_targets,
            attempts=session.attempts,
            remaining_attempts=session.remaining_attempts,
            deadline_unix=(
                self._timer.deadline_unix if self._stage is ControllerStage.PLAYING else None
            ),
            logs=tuple(self._logs),
            winner=winner,
            answer=answer,
            event_message=self._event_message,
            stats_save_error=self._stats_save_error,
        )

    def set_state_callback(self, callback: SnapshotCallback | None) -> None:
        """UI 상태 갱신용 비동기 콜백 함수를 연결하거나 해제한다."""
        self._on_state_change = callback

    def can_start_lobby(self) -> bool:
        """현재 로비 인원이 모드 조건을 충족하여 게임을 시작할 수 있는지 반환한다."""
        return (
            self._stage is ControllerStage.LOBBY
            and self._mode.is_valid_player_count(len(self._lobby_players))
        )

    async def join_lobby(self, user_id: int, display_name: str) -> GameSnapshot:
        """로비에 새 참가자를 추가한다."""
        async with self._lock:
            if self._stage is not ControllerStage.LOBBY:
                raise RuntimeError("로비 단계에서만 참가할 수 있다.")
            if self._mode is GameMode.PVE:
                raise ValueError("PvE 모드는 추가 참가자를 받지 않는다.")
            if any(p.user_id == user_id for p in self._lobby_players):
                raise ValueError("이미 로비에 참가한 유저이다.")
            if len(self._lobby_players) >= self._mode.max_players:
                raise ValueError(
                    f"{self._mode.display_name} 모드는 최대 {self._mode.max_players}명까지 참가할 수 있다."
                )

            existing = {p.name for p in self._lobby_players}
            safe_name = _sanitize_player_name(display_name, existing, mode=self._mode)
            player = Player(name=safe_name, user_id=user_id)
            self._lobby_players.append(player)
            self._event_message = f"{player.name}님이 로비에 참가했다."
            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def add_bot_player(self, requester_id: int) -> GameSnapshot:
        """단독 시연 및 테스트용 가상 AI 참가자를 로비에 추가한다."""
        async with self._lock:
            if self._stage is not ControllerStage.LOBBY:
                raise RuntimeError("로비 단계에서만 테스트 AI를 추가할 수 있다.")
            if requester_id != self._host_id:
                raise PermissionError("방장만 테스트 AI를 추가할 수 있다.")
            if self._mode is GameMode.PVE:
                raise ValueError("PvE 모드는 컴퓨터가 이미 상대로 등록되어 있다.")
            if len(self._lobby_players) >= self._mode.max_players:
                raise ValueError(
                    f"{self._mode.display_name} 모드는 최대 {self._mode.max_players}명까지 참가할 수 있다."
                )

            ai_index = abs(self._next_ai_id)
            existing = {p.name for p in self._lobby_players}
            ai_name = _sanitize_player_name(f"테스트AI{ai_index}", existing, mode=self._mode)
            ai_player = Player(name=ai_name, is_computer=True, user_id=self._next_ai_id)
            self._next_ai_id -= 1
            self._lobby_players.append(ai_player)
            self._event_message = f"{ai_player.name}가 로비에 추가되었다."
            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def leave_lobby(self, user_id: int) -> GameSnapshot:
        """로비에서 참가자를 제외한다. 방장이 나가면 로비를 취소한다."""
        async with self._lock:
            if self._stage is not ControllerStage.LOBBY:
                raise RuntimeError("로비 단계에서만 나갈 수 있다.")
            if user_id == self._host_id:
                self._stage = ControllerStage.ABORTED
                self._event_message = "방장이 나가 로비가 취소되었다."
                snap = self.snapshot
            else:
                target = next((p for p in self._lobby_players if p.user_id == user_id), None)
                if target is None:
                    raise ValueError("로비에 참가하지 않은 유저이다.")
                self._lobby_players.remove(target)
                self._event_message = f"{target.name}님이 로비에서 나갔다."
                snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def start_game(self, requester_id: int) -> GameSnapshot:
        """로비 인원을 확정하고 세션 생성 후 비밀 숫자 설정 또는 즉시 시작 단계로 전환한다."""
        async with self._lock:
            if self._stage is not ControllerStage.LOBBY:
                raise RuntimeError("로비 단계에서만 게임을 시작할 수 있다.")
            if requester_id != self._host_id:
                raise PermissionError("방장만 게임을 시작할 수 있다.")
            if not self._mode.is_valid_player_count(len(self._lobby_players)):
                raise InvalidInputException(
                    f"{self._mode.display_name} 모드는 "
                    f"{self._mode.min_players}~{self._mode.max_players}명이 필요하다."
                )

            session = create_session(self._mode, self._lobby_players, rng=self._rng)
            session.add_listener(self._bridge)
            self._session = session
            self._pending_ai_player = None

            if self._mode is GameMode.PVE:
                self._stage = ControllerStage.PLAYING
                self._event_message = "컴퓨터의 비밀 숫자가 설정되었다. 게임을 시작한다."
                session.start_turns()
            else:
                self._stage = ControllerStage.SETUP
                for player in session.players:
                    if player.is_computer:
                        session.set_secret(player, SecretNumber.random(self._rng))
                if session.is_all_secrets_set():
                    self._stage = ControllerStage.PLAYING
                    session.start_turns()
                else:
                    self._event_message = (
                        "모든 참가자는 비밀 숫자 입력 버튼으로 3자리 숫자를 설정한다."
                    )

            self._schedule_pending_ai_locked()
            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def submit_secret(self, user_id: int, raw_input: str) -> GameSnapshot:
        """SETUP 단계에서 해당 유저의 비밀 숫자를 검증·저장하고 전원 완료 시 턴을 시작한다."""
        async with self._lock:
            if self._stage is not ControllerStage.SETUP or self._session is None:
                raise RuntimeError("비밀 숫자 설정 단계에서만 입력할 수 있다.")

            player = self._find_session_player(user_id)
            if player is None:
                raise PermissionError("현재 게임에 참가하지 않은 유저이다.")
            if player.has_secret:
                raise ValueError("이미 비밀 숫자를 설정했다.")

            self._session.set_secret(player, raw_input)
            self._event_message = f"{player.name}님이 비밀 숫자 설정을 완료했다."

            if self._session.is_all_secrets_set():
                self._stage = ControllerStage.PLAYING
                self._session.start_turns()
                self._schedule_pending_ai_locked()

            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def submit_guess(
        self,
        user_id: int,
        raw_input: str,
        *,
        target_user_id: int | None = None,
    ) -> tuple[GuessResult, GameSnapshot]:
        """현재 턴 유저의 추측 숫자를 검증·판정하고 상태를 갱신한다.

        형식 오류 시 InvalidInputException을 발생시키며 턴·횟수·타이머를 유지한다.
        """
        async with self._lock:
            if self._stage is not ControllerStage.PLAYING or self._session is None:
                raise RuntimeError("진행 중인 게임에서만 추측할 수 있다.")

            attacker = self._session.current_player
            if attacker is None or attacker.user_id != user_id:
                raise PermissionError("현재 본인의 턴이 아니다.")

            target = self._resolve_target(attacker, target_user_id)
            result = self._session.guess(attacker, target, raw_input)
            self._schedule_pending_ai_locked()
            snap = self.snapshot
        await self._emit_state(snap)
        return result, snap

    async def give_up(
        self,
        user_id: int,
        reason: str = GameSession.REASON_GIVE_UP,
    ) -> GameSnapshot:
        """현재 턴 유저를 기권 처리한다."""
        async with self._lock:
            if self._stage is not ControllerStage.PLAYING or self._session is None:
                raise RuntimeError("진행 중인 게임에서만 기권할 수 있다.")

            current = self._session.current_player
            if current is None or current.user_id != user_id:
                raise PermissionError("현재 본인의 턴일 때만 기권할 수 있다.")

            self._session.give_up(current, reason)
            self._schedule_pending_ai_locked()
            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    async def cancel_game(
        self,
        requester_id: int | None = None,
        *,
        reason: str = "게임이 취소되어 무효 처리되었다.",
    ) -> GameSnapshot:
        """로비·설정·진행 중인 게임을 취소하고 무효(ABORTED) 처리한다."""
        async with self._lock:
            if self._stage in (ControllerStage.FINISHED, ControllerStage.ABORTED):
                return self.snapshot

            if requester_id is not None and not self._can_cancel(requester_id):
                raise PermissionError("게임을 취소할 권한이 없다.")

            self._stop_background_tasks()
            self._event_message = reason

            if self._session is not None:
                self._session.abort()
            else:
                self._stage = ControllerStage.ABORTED

            snap = self.snapshot
        await self._emit_state(snap)
        return snap

    def _can_cancel(self, requester_id: int) -> bool:
        if requester_id == self._host_id:
            return True
        if self._stage is ControllerStage.SETUP and self._session is not None:
            return self._find_session_player(requester_id) is not None
        return False

    def _find_session_player(self, user_id: int) -> Player | None:
        if self._session is None:
            return None
        return next((p for p in self._session.players if p.user_id == user_id), None)

    def _resolve_target(self, attacker: Player, target_user_id: int | None) -> Player:
        assert self._session is not None
        targets = self._session.get_targets(attacker)
        if not targets:
            raise ValueError("공격할 수 있는 상대가 없다.")

        if self._mode in (GameMode.PVE, GameMode.DUEL):
            return targets[0]

        if target_user_id is None:
            raise InvalidInputException("다인 PvP 모드에서는 공격할 상대를 선택해야 한다.")

        target = next((t for t in targets if t.user_id == target_user_id), None)
        if target is None:
            raise ValueError("유효하지 않은 공격 대상이다.")
        return target

    def _to_player_info(self, player: Player) -> PlayerInfo:
        uid = player.user_id if player.user_id is not None else 0
        return PlayerInfo(
            user_id=uid,
            name=player.name,
            is_computer=player.is_computer,
            alive=player.alive,
            has_secret=player.has_secret,
        )

    def _append_log(self, line: str) -> None:
        self._logs.append(line)

    def _on_session_turn_started(self, player: Player) -> None:
        self._turn_seq += 1
        self._append_log(f"[시스템] {player.name}님 차례다. ({int(self._timer.duration)}초)")
        self._event_message = f"{player.name}님의 차례다."
        self._active_timer_token = self._timer.restart()
        self._pending_ai_player = player if player.is_computer else None

    def _on_session_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        self._turn_seq += 1
        self._stop_background_tasks()
        self._stage = ControllerStage.FINISHED

        if winner is not None:
            message = f"[종료] {winner.name}님이 승리했다!"
        elif answer is not None:
            message = f"[종료] 실패했다. 정답은 {answer}이다."
        else:
            message = "[종료] 게임이 종료되었다."

        self._append_log(message)
        self._event_message = message
        self._save_stats_safely()

    def _on_session_aborted(self) -> None:
        self._turn_seq += 1
        self._stop_background_tasks()
        self._stage = ControllerStage.ABORTED
        self._append_log("[시스템] 게임이 무효 처리되었다.")

    def _save_stats_safely(self) -> None:
        if self._session is None:
            return
        try:
            self._stats_repository.record_result(
                self._session.mode,
                list(self._session.players),
                self._session.winner,
            )
            self._stats_save_error = None
        except (OSError, ValueError) as exc:
            self._stats_save_error = f"전적 저장에 실패했다: {exc}"
            self._append_log(f"[경고] {self._stats_save_error}")

    def _stop_background_tasks(self) -> None:
        self._active_timer_token = None
        self._timer.stop()
        self._pending_ai_player = None
        ai_task = self._ai_task
        self._ai_task = None
        if ai_task is not None and not ai_task.done():
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if ai_task is not current:
                ai_task.cancel()

    def _schedule_pending_ai_locked(self) -> None:
        ai_player = self._pending_ai_player
        self._pending_ai_player = None
        if ai_player is None or self._stage is not ControllerStage.PLAYING:
            return
        old_task = self._ai_task
        if old_task is not None and not old_task.done():
            old_task.cancel()
        expected_seq = self._turn_seq
        loop = asyncio.get_running_loop()
        self._ai_task = loop.create_task(self._run_ai_turn(expected_seq, ai_player))

    async def _run_ai_turn(self, expected_seq: int, ai_player: Player) -> None:
        try:
            if self._ai_delay_seconds > 0:
                await asyncio.sleep(self._ai_delay_seconds)
        except asyncio.CancelledError:
            return

        snap: GameSnapshot | None = None
        async with self._lock:
            if (
                self._stage is not ControllerStage.PLAYING
                or self._session is None
                or self._turn_seq != expected_seq
                or self._session.current_player is not ai_player
            ):
                return

            self._ai_task = None
            targets = self._session.get_targets(ai_player)
            if not targets:
                return
            target = self._rng.choice(targets)
            guess_text = self._generate_ai_guess(ai_player, target)
            self._session.guess(ai_player, target, guess_text)
            self._schedule_pending_ai_locked()
            snap = self.snapshot

        if snap is not None:
            await self._emit_state(snap)

    def _generate_ai_guess(self, ai_player: Player, target: Player) -> str:
        key = (ai_player.user_id or 0, target.user_id or 0)
        used = self._ai_guess_history.setdefault(key, set())
        for _ in range(50):
            candidate = str(SecretNumber.random(self._rng))
            if candidate not in used:
                used.add(candidate)
                return candidate
        digits = [str(d) for d in range(GameRules.MIN_DIGIT, GameRules.MAX_DIGIT + 1)]
        for a in digits:
            for b in digits:
                if b == a:
                    continue
                for c in digits:
                    if c in (a, b):
                        continue
                    candidate = f"{a}{b}{c}"
                    if candidate not in used:
                        used.add(candidate)
                        return candidate
        return str(SecretNumber.random(self._rng))

    async def _handle_timeout(self, timer_token: int) -> None:
        snap: GameSnapshot | None = None
        async with self._lock:
            if (
                self._stage is not ControllerStage.PLAYING
                or self._session is None
                or self._active_timer_token != timer_token
                or self._timer.generation != timer_token
            ):
                return

            current = self._session.current_player
            if current is None:
                return

            self._session.give_up(current, GameSession.REASON_TIMEOUT)
            self._schedule_pending_ai_locked()
            snap = self.snapshot

        if snap is not None:
            await self._emit_state(snap)

    async def _emit_state(self, snapshot: GameSnapshot) -> None:
        if self._on_state_change is None:
            return
        await self._on_state_change(snapshot)


class SessionManager:
    """Discord 채널 ID별로 독립된 GameController 인스턴스를 격리 관리한다."""

    def __init__(self, stats_repository: StatsRepositoryProtocol) -> None:
        """공용 전적 저장소를 주입받아 세션 관리자를 초기화한다."""
        self._stats_repository: StatsRepositoryProtocol = stats_repository
        self._controllers: dict[int, GameController] = {}

    def get(self, channel_id: int) -> GameController | None:
        """지정한 채널에 연결된 컨트롤러를 반환한다. 없으면 None이다."""
        return self._controllers.get(channel_id)

    def has_active_game(self, channel_id: int) -> bool:
        """지정한 채널에 활성 게임(로비·설정·진행 중)이 존재하는지 반환한다."""
        controller = self._controllers.get(channel_id)
        return controller is not None and controller.is_active

    def create(
        self,
        channel_id: int,
        mode: GameMode,
        host_id: int,
        host_name: str,
        *,
        on_state_change: SnapshotCallback | None = None,
        turn_seconds: float = GameRules.TURN_SECONDS,
        ai_delay_seconds: float = 1.0,
        rng: _random.Random | None = None,
    ) -> GameController:
        """채널에 새 게임 컨트롤러를 생성해 등록한다. 진행 중인 게임이 있으면 예외를 발생시킨다."""
        if self.has_active_game(channel_id):
            raise RuntimeError("이 채널에서는 이미 숫자야구 게임이 진행 중이다.")

        controller = GameController(
            channel_id=channel_id,
            mode=mode,
            host_id=host_id,
            host_name=host_name,
            stats_repository=self._stats_repository,
            on_state_change=on_state_change,
            turn_seconds=turn_seconds,
            ai_delay_seconds=ai_delay_seconds,
            rng=rng,
        )
        self._controllers[channel_id] = controller
        return controller

    def remove(self, channel_id: int, controller: GameController | None = None) -> None:
        """채널의 컨트롤러 매핑을 제거한다. controller 지정 시 동일 인스턴스일 때만 제거한다."""
        current = self._controllers.get(channel_id)
        if current is None:
            return
        if controller is not None and current is not controller:
            return
        self._controllers.pop(channel_id, None)

    async def abort_all(self, *, reason: str = "봇 종료로 인해 게임이 무효 처리되었다.") -> None:
        """관리 중인 모든 활성 세션을 안전하게 취소하고 타이머·AI 태스크를 정리한다."""
        controllers = list(self._controllers.values())
        self._controllers.clear()
        for controller in controllers:
            if controller.is_active:
                await controller.cancel_game(reason=reason)
