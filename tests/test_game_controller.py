"""GameController, GameRegistry, TurnTimer 단위 테스트.

Discord에 접속하지 않고 컨트롤러만 실행한다. 전적 저장소는 호출 내용을 적어 두는 가짜 객체를 쓴다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
import random

import pytest

from baseball.controller.game_controller import (
    ControllerStage,
    GameController,
    GameRegistry,
    GameSnapshot,
)
from baseball.controller.turn_timer import TurnTimer
from baseball.model.enums import GameMode
from baseball.model.exceptions import InvalidInputException
from baseball.model.player import Player

HOST, GUEST, THIRD = 111, 222, 333


class RecordingRepository:
    """record_result 호출을 (모드, 참가자 ID 목록, 승자 ID)로 적어 두는 가짜 저장소."""

    def __init__(self) -> None:
        self.results: list[tuple[GameMode, list[int | None], int | None]] = []

    def record_result(
        self,
        mode: GameMode,
        players: Sequence[Player],
        winner: Player | None,
    ) -> None:
        winner_id = winner.user_id if winner is not None else None
        self.results.append((mode, [player.user_id for player in players], winner_id))


def make_controller(
    mode: GameMode,
    repository: RecordingRepository | None = None,
    **options: float,
) -> GameController:
    """방장 '철수'가 들어 있는 로비 상태의 컨트롤러를 만든다."""
    return GameController(
        1,
        mode,
        HOST,
        "철수",
        repository if repository is not None else RecordingRepository(),
        rng=random.Random(7),
        **options,
    )


async def start_duel(
    repository: RecordingRepository | None = None,
    **options: float,
) -> GameController:
    """두 사람 모두 비밀 숫자 123을 정하고 턴이 시작된 1:1 게임을 만든다."""
    controller = make_controller(GameMode.DUEL, repository, **options)
    await controller.join_lobby(GUEST, "영희")
    await controller.start_game(HOST)
    await controller.submit_secret(HOST, "123")
    await controller.submit_secret(GUEST, "123")
    return controller


def current_id(controller: GameController) -> int:
    current = controller.snapshot.current_player
    assert current is not None
    return current.user_id


class TestLobby:
    """로비 참가, 퇴장, 시작 조건을 검증한다."""

    def test_join_leave_and_limits(self) -> None:
        async def scenario() -> None:
            controller = make_controller(GameMode.DUEL)
            assert controller.can_start_lobby() is False

            snapshot = await controller.join_lobby(GUEST, "영희")
            assert [player.name for player in snapshot.players] == ["철수", "영희"]
            assert controller.can_start_lobby() is True
            with pytest.raises(ValueError):
                await controller.join_lobby(GUEST, "영희")
            with pytest.raises(RuntimeError):
                await controller.join_lobby(THIRD, "민수")

            snapshot = await controller.leave_lobby(GUEST)
            assert [player.user_id for player in snapshot.players] == [HOST]
            with pytest.raises(ValueError):
                await controller.leave_lobby(GUEST)

            snapshot = await controller.leave_lobby(HOST)
            assert snapshot.stage is ControllerStage.ABORTED
            assert controller.is_active is False

        asyncio.run(scenario())

    def test_pve_lobby_does_not_accept_others(self) -> None:
        async def scenario() -> None:
            controller = make_controller(GameMode.PVE)
            assert controller.can_start_lobby() is True
            with pytest.raises(RuntimeError):
                await controller.join_lobby(GUEST, "영희")

        asyncio.run(scenario())

    def test_discord_names_are_fitted_to_game_rule(self) -> None:
        async def scenario() -> list[str]:
            controller = GameController(
                1, GameMode.MULTI, HOST, "  아주아주긴  디스코드닉네임  ", RecordingRepository()
            )
            await controller.join_lobby(GUEST, "철수")
            await controller.join_lobby(THIRD, "철수")
            await controller.join_lobby(444, Player.COMPUTER_NAME)
            return [player.name for player in controller.snapshot.players]

        names = asyncio.run(scenario())
        assert names[0] == "아주아주긴 디스코드"
        assert names[1:3] == ["철수", "철수2"]
        assert names[3] == Player.COMPUTER_NAME + "2"
        assert all(1 <= len(name) <= 10 for name in names)

    def test_only_host_can_start_with_enough_players(self) -> None:
        async def scenario() -> None:
            controller = make_controller(GameMode.MULTI)
            await controller.join_lobby(GUEST, "영희")
            with pytest.raises(PermissionError):
                await controller.start_game(GUEST)
            with pytest.raises(InvalidInputException):
                await controller.start_game(HOST)
            assert controller.stage is ControllerStage.LOBBY

            await controller.join_lobby(THIRD, "민수")
            snapshot = await controller.start_game(HOST)
            assert snapshot.stage is ControllerStage.SETUP
            assert snapshot.deadline_unix is not None
            await controller.cancel_game(reason="테스트 종료")

        asyncio.run(scenario())


class TestGameFlow:
    """비밀 숫자 설정부터 종료까지의 진행과 전적 기록을 검증한다."""

    def test_pve_starts_at_once_against_computer(self) -> None:
        async def scenario() -> GameSnapshot:
            controller = make_controller(GameMode.PVE)
            snapshot = await controller.start_game(HOST)
            await controller.cancel_game(reason="테스트 종료")
            return snapshot

        snapshot = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.PLAYING
        assert snapshot.current_player is not None
        assert snapshot.current_player.name == "철수"
        assert snapshot.remaining_attempts == 10
        assert [target.is_computer for target in snapshot.valid_targets] == [True]
        assert snapshot.deadline_unix is not None
        assert snapshot.logs == ()

    def test_duel_result_is_recorded_with_discord_user_ids(self) -> None:
        async def scenario() -> tuple[GameSnapshot, int, RecordingRepository]:
            repository = RecordingRepository()
            controller = make_controller(GameMode.DUEL, repository)
            await controller.join_lobby(GUEST, "영희")
            await controller.start_game(HOST)
            snapshot = await controller.submit_secret(HOST, "123")
            assert snapshot.stage is ControllerStage.SETUP
            assert snapshot.secret_ready_ids == frozenset({HOST})
            with pytest.raises(ValueError):
                await controller.submit_secret(HOST, "456")
            with pytest.raises(InvalidInputException):
                await controller.submit_secret(GUEST, "112")
            with pytest.raises(PermissionError):
                await controller.submit_secret(THIRD, "123")
            snapshot = await controller.submit_secret(GUEST, "123")
            assert snapshot.stage is ControllerStage.PLAYING

            first = current_id(controller)
            result, snapshot = await controller.submit_guess(first, "456")
            assert str(result) == "OUT!!"
            second = current_id(controller)
            assert second != first
            result, snapshot = await controller.submit_guess(second, "123")
            assert result.is_correct is True
            return snapshot, second, repository

        snapshot, winner_id, repository = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.FINISHED
        assert snapshot.winner is not None
        assert snapshot.winner.user_id == winner_id
        assert snapshot.stats_save_error is None
        assert snapshot.deadline_unix is None
        assert len(snapshot.logs) == 2
        assert repository.results == [(GameMode.DUEL, [HOST, GUEST], winner_id)]

    def test_out_of_turn_actions_are_rejected(self) -> None:
        async def scenario() -> None:
            controller = await start_duel()
            waiting = GUEST if current_id(controller) == HOST else HOST
            before = controller.snapshot
            with pytest.raises(PermissionError):
                await controller.submit_guess(waiting, "456")
            with pytest.raises(PermissionError):
                await controller.give_up(waiting)
            with pytest.raises(PermissionError):
                await controller.submit_guess(THIRD, "456")
            assert controller.snapshot == before

        asyncio.run(scenario())

    def test_format_error_keeps_turn_and_remaining_time(self) -> None:
        async def scenario() -> tuple[GameSnapshot, GameSnapshot, GameSnapshot]:
            controller = make_controller(GameMode.PVE, turn_seconds=0.4)
            before = await controller.start_game(HOST)
            await asyncio.sleep(0.25)
            with pytest.raises(InvalidInputException):
                await controller.submit_guess(HOST, "112")
            after_error = controller.snapshot
            # 제한 시간을 다시 재지 않았다면 처음 시작한 지 0.4초 뒤에 시간 초과가 된다.
            await asyncio.sleep(0.3)
            return before, after_error, controller.snapshot

        before, after_error, final = asyncio.run(scenario())
        assert after_error == before
        assert final.stage is ControllerStage.FINISHED
        assert final.attempts == 0

    def test_multi_keeps_every_guess_in_log_until_winner(self) -> None:
        async def scenario() -> tuple[GameSnapshot, GameSnapshot, int, RecordingRepository]:
            repository = RecordingRepository()
            controller = make_controller(GameMode.MULTI, repository)
            await controller.join_lobby(GUEST, "영희")
            await controller.join_lobby(THIRD, "민수")
            await controller.start_game(HOST)
            for user_id in (HOST, GUEST, THIRD):
                await controller.submit_secret(user_id, "123")

            for _ in range(30):
                target = controller.snapshot.valid_targets[0]
                with pytest.raises(ValueError):
                    await controller.submit_guess(current_id(controller), "456")
                await controller.submit_guess(
                    current_id(controller), "456", target_user_id=target.user_id
                )
            after_thirty = controller.snapshot

            target = controller.snapshot.valid_targets[0]
            _, snapshot = await controller.submit_guess(
                current_id(controller), "123", target_user_id=target.user_id
            )
            assert snapshot.stage is ControllerStage.PLAYING
            assert [player.user_id for player in snapshot.eliminated_players] == [target.user_id]

            winner_id = current_id(controller)
            last_target = controller.snapshot.valid_targets[0]
            _, snapshot = await controller.submit_guess(
                winner_id, "123", target_user_id=last_target.user_id
            )
            return after_thirty, snapshot, winner_id, repository

        after_thirty, final, winner_id, repository = asyncio.run(scenario())
        assert len(after_thirty.logs) == 30
        assert all("차례" not in line for line in after_thirty.logs)
        assert final.stage is ControllerStage.FINISHED
        assert final.winner is not None and final.winner.user_id == winner_id
        assert sum("→" in line for line in final.logs) == 32
        assert sum(line.startswith("[탈락]") for line in final.logs) == 2
        assert repository.results == [(GameMode.MULTI, [HOST, GUEST, THIRD], winner_id)]

    def test_pve_give_up_reveals_answer_and_is_recorded_as_loss(self) -> None:
        async def scenario() -> tuple[GameSnapshot, RecordingRepository]:
            repository = RecordingRepository()
            controller = make_controller(GameMode.PVE, repository)
            await controller.start_game(HOST)
            snapshot = await controller.give_up(HOST)
            with pytest.raises(RuntimeError):
                await controller.submit_guess(HOST, "123")
            return snapshot, repository

        snapshot, repository = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.FINISHED
        assert snapshot.winner is None
        assert snapshot.answer is not None and len(snapshot.answer) == 3
        assert snapshot.logs == ("[기권] 철수",)
        assert repository.results == [(GameMode.PVE, [HOST], None)]


class TestTimeouts:
    """턴 제한 시간과 설정 제한 시간 처리를 검증한다."""

    def test_pve_turn_timeout_ends_game_as_loss(self) -> None:
        async def scenario() -> tuple[GameSnapshot, RecordingRepository]:
            repository = RecordingRepository()
            controller = make_controller(GameMode.PVE, repository, turn_seconds=0.05)
            await controller.start_game(HOST)
            await asyncio.sleep(0.3)
            return controller.snapshot, repository

        snapshot, repository = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.FINISHED
        assert snapshot.winner is None
        assert snapshot.logs == ("[시간 초과] 철수",)
        assert repository.results == [(GameMode.PVE, [HOST], None)]

    def test_duel_turn_timeout_gives_win_to_opponent(self) -> None:
        async def scenario() -> tuple[GameSnapshot, int]:
            controller = await start_duel(turn_seconds=0.05)
            slow_player = current_id(controller)
            await asyncio.sleep(0.3)
            return controller.snapshot, slow_player

        snapshot, slow_player = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.FINISHED
        assert snapshot.winner is not None
        assert snapshot.winner.user_id != slow_player

    def test_setup_timeout_aborts_without_record(self) -> None:
        async def scenario() -> tuple[GameSnapshot, RecordingRepository]:
            repository = RecordingRepository()
            controller = make_controller(GameMode.DUEL, repository, setup_seconds=0.05)
            await controller.join_lobby(GUEST, "영희")
            await controller.start_game(HOST)
            await controller.submit_secret(HOST, "123")
            await asyncio.sleep(0.3)
            return controller.snapshot, repository

        snapshot, repository = asyncio.run(scenario())
        assert snapshot.stage is ControllerStage.ABORTED
        assert repository.results == []

    def test_timer_ignores_restarted_and_stopped_runs(self) -> None:
        async def scenario() -> None:
            fired: list[int] = []

            async def on_timeout(token: int) -> None:
                fired.append(token)

            timer = TurnTimer(on_timeout)
            first = timer.start(0.05)
            second = timer.start(0.05)
            assert timer.is_current(second) and not timer.is_current(first)
            assert timer.deadline_unix is not None
            await asyncio.sleep(0.2)
            assert fired == [second]

            timer.start(0.05)
            timer.stop()
            assert timer.is_running is False and timer.deadline_unix is None
            await asyncio.sleep(0.15)
            assert fired == [second]

        asyncio.run(scenario())


class TestCancel:
    """단계별 취소 권한과 무효 처리를 검증한다."""

    def test_cancel_permission_depends_on_stage(self) -> None:
        async def scenario() -> RecordingRepository:
            repository = RecordingRepository()
            lobby = make_controller(GameMode.DUEL, repository)
            await lobby.join_lobby(GUEST, "영희")
            with pytest.raises(PermissionError):
                await lobby.cancel_game(GUEST)
            await lobby.start_game(HOST)
            with pytest.raises(PermissionError):
                await lobby.cancel_game(THIRD)
            snapshot = await lobby.cancel_game(GUEST, reason="영희님이 취소했다.")
            assert snapshot.stage is ControllerStage.ABORTED
            assert snapshot.event_message == "영희님이 취소했다."
            # 이미 끝난 게임을 다시 취소해도 오류 없이 같은 상태를 돌려준다.
            assert (await lobby.cancel_game(reason="다시 취소")).event_message == "영희님이 취소했다."

            playing = await start_duel(repository)
            with pytest.raises(PermissionError):
                await playing.cancel_game(HOST)
            snapshot = await playing.cancel_game(reason="봇 종료")
            assert snapshot.stage is ControllerStage.ABORTED
            assert snapshot.deadline_unix is None
            with pytest.raises(RuntimeError):
                await playing.give_up(HOST)
            return repository

        assert asyncio.run(scenario()).results == []


class TestScreenUpdates:
    """화면 갱신 함수가 응답을 막지 않고 뒤에서 호출되는지 검증한다."""

    def test_handler_runs_after_the_action_returns(self) -> None:
        async def scenario() -> list[ControllerStage]:
            stages: list[ControllerStage] = []

            async def handler(snapshot: GameSnapshot) -> None:
                stages.append(snapshot.stage)

            controller = make_controller(GameMode.PVE)
            controller.set_snapshot_handler(handler)
            await controller.start_game(HOST)
            assert stages == []
            await controller.wait_published()
            assert stages == [ControllerStage.PLAYING]
            await controller.give_up(HOST)
            await controller.wait_published()
            return stages

        assert asyncio.run(scenario()) == [ControllerStage.PLAYING, ControllerStage.FINISHED]

    def test_handler_error_does_not_stop_the_game(self) -> None:
        async def scenario() -> GameSnapshot:
            async def broken_handler(snapshot: GameSnapshot) -> None:
                raise RuntimeError("화면 갱신 실패")

            controller = make_controller(GameMode.PVE)
            controller.set_snapshot_handler(broken_handler)
            await controller.start_game(HOST)
            await controller.wait_published()
            snapshot = await controller.give_up(HOST)
            await controller.wait_published()
            return snapshot

        assert asyncio.run(scenario()).stage is ControllerStage.FINISHED


class TestRegistry:
    """채널별 게임 관리를 검증한다."""

    def test_one_game_per_channel_and_abort_all(self) -> None:
        async def scenario() -> None:
            registry = GameRegistry(RecordingRepository())
            first = registry.create(10, GameMode.PVE, HOST, "철수")
            with pytest.raises(RuntimeError):
                registry.create(10, GameMode.DUEL, GUEST, "영희")
            other = registry.create(20, GameMode.DUEL, GUEST, "영희")
            assert registry.get_active(10) is first
            assert registry.get_active(30) is None

            await first.start_game(HOST)
            await first.give_up(HOST)
            assert registry.get_active(10) is None
            replacement = registry.create(10, GameMode.PVE, HOST, "철수")

            assert await registry.abort_all("봇 종료") == 2
            assert other.stage is ControllerStage.ABORTED
            assert replacement.stage is ControllerStage.ABORTED
            assert replacement.snapshot.event_message == "봇 종료"
            assert registry.get_active(20) is None

        asyncio.run(scenario())
