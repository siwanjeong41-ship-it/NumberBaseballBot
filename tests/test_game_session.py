"""GameSession 및 GameListener 도메인 엔진 단위 테스트."""

from __future__ import annotations

import random

import pytest

from baseball.model.enums import GameMode, GamePhase
from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.listener import GameListener
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber
from baseball.model.session import (
    DuelSession,
    GameSession,
    MultiSession,
    PveSession,
    PvpSession,
    create_session,
)



class EventRecorder(GameListener):
    """테스트 검증을 위해 세션 이벤트를 순서대로 기록하는 리스너."""

    def __init__(self) -> None:
        self.events: list[tuple[object, ...]] = []

    def on_turn_order_decided(self, order: tuple[Player, ...]) -> None:
        self.events.append(("order", tuple(p.name for p in order)))

    def on_turn_started(self, player: Player) -> None:
        self.events.append(("turn", player.name))

    def on_guess_judged(
        self,
        attacker: Player,
        target: Player,
        guess: SecretNumber,
        result: GuessResult,
        remaining_attempts: int | None,
    ) -> None:
        self.events.append(
            ("guess", attacker.name, target.name, str(guess), str(result), remaining_attempts)
        )

    def on_eliminated(self, player: Player) -> None:
        self.events.append(("eliminated", player.name))

    def on_gave_up(self, player: Player, reason: str) -> None:
        self.events.append(("gave_up", player.name, reason))

    def on_finished(self, winner: Player | None, answer: SecretNumber | None) -> None:
        self.events.append(
            (
                "finished",
                winner.name if winner is not None else None,
                str(answer) if answer is not None else None,
            )
        )

    def on_aborted(self) -> None:
        self.events.append(("aborted",))


class TestPvESession:
    """PvE 모드의 시도 횟수 제한, 형식 오류 유지, 승패·시간 초과 처리를 검증한다."""

    def test_win_and_ignore_invalid_input(self) -> None:
        user = Player("철수")
        computer = Player.computer(SecretNumber.parse("472"))
        recorder = EventRecorder()
        session = PveSession([user], computer=computer)
        session.add_listener(recorder)

        assert session.players == (user,)
        assert session.is_all_secrets_set() is True
        assert session.start_turns() is user
        assert session.get_targets(user) == [computer]

        # 형식 오류 입력은 시도 횟수를 차감하지 않는다.
        with pytest.raises(InvalidInputException):
            session.guess(user, computer, "112")
        assert session.attempts == 0
        assert session.remaining_attempts == 10

        out_result = session.guess(user, computer, "135")
        assert str(out_result) == "OUT!!"
        assert session.remaining_attempts == 9

        win_result = session.guess(user, computer, "472")
        assert win_result.is_correct is True
        assert session.is_finished is True
        assert session.winner is user
        assert session.answer is None
        assert recorder.events[-1] == ("finished", "철수", None)

    def test_fail_after_ten_attempts_reveals_answer(self) -> None:
        user = Player("영희")
        computer = Player.computer(SecretNumber.parse("789"))
        recorder = EventRecorder()
        session = PveSession([user], computer=computer)
        session.add_listener(recorder)
        session.start_turns()

        for _ in range(10):
            session.guess(user, computer, "123")

        assert session.is_finished is True
        assert session.winner is None
        assert str(session.answer) == "789"
        assert session.remaining_attempts == 0
        assert recorder.events[-1] == ("finished", None, "789")

    def test_timeout_ends_pve_as_failure(self) -> None:
        user = Player("민수")
        computer = Player.computer(SecretNumber.parse("345"))
        recorder = EventRecorder()
        session = PveSession([user], computer=computer)
        session.add_listener(recorder)
        session.start_turns()

        session.give_up(user, GameSession.REASON_TIMEOUT)

        assert session.is_finished is True
        assert session.winner is None
        assert str(session.answer) == "345"
        assert recorder.events[-2:] == [
            ("gave_up", "민수", "시간 초과"),
            ("finished", None, "345"),
        ]

    def test_rejects_computer_name_for_user(self) -> None:
        with pytest.raises(InvalidInputException):
            PveSession([Player(Player.COMPUTER_NAME)])

    def test_player_repr_hides_secret(self) -> None:
        computer = Player.computer(SecretNumber.parse("472"))
        assert "472" not in repr(computer)


class TestDuelSession:
    """1:1 PvP 모드의 비밀 숫자 설정, 턴 교대, 기권, 승리 처리를 검증한다."""

    def test_turn_alternation_and_win(self) -> None:
        p1, p2 = Player("홍길동", user_id=101), Player("김철수", user_id=202)
        session = DuelSession([p1, p2], rng=random.Random(1))

        assert session.is_all_secrets_set() is False
        session.set_secret(p1, "123")
        session.set_secret(p2, "456")
        assert session.is_all_secrets_set() is True

        first = session.start_turns()
        second = p2 if first is p1 else p1
        assert session.get_targets(first) == [second]

        # 형식 오류 입력 시 턴이 유지된다.
        with pytest.raises(InvalidInputException):
            session.guess(first, second, "099")
        assert session.current_player is first

        session.guess(first, second, "789")
        assert session.current_player is second

        session.guess(second, first, str(first.secret))
        assert session.is_finished is True
        assert session.winner is second
        assert first.alive is False

    def test_give_up_grants_opponent_win(self) -> None:
        p1, p2 = Player("유저A"), Player("유저B")
        session = DuelSession([p1, p2], rng=random.Random(2))
        session.set_secret(p1, "123")
        session.set_secret(p2, "456")

        first = session.start_turns()
        opponent = p2 if first is p1 else p1

        session.give_up(first, GameSession.REASON_GIVE_UP)
        assert session.is_finished is True
        assert session.winner is opponent
        assert first.alive is False


class TestMultiSessionAndAbort:
    """다인 PvP 모드의 탈락·스킵·최후 1인 우승과 무효 처리를 검증한다."""

    def test_eliminates_target_skips_turn_and_finishes_on_give_up(self) -> None:
        players = [Player("가"), Player("나"), Player("다")]
        recorder = EventRecorder()
        session = MultiSession(players, rng=random.Random(7))
        session.add_listener(recorder)
        for player, code in zip(players, ["123", "456", "789"]):
            session.set_secret(player, code)

        session.start_turns()
        first, second, third = session.turn_order

        # 첫 번째 참가자가 두 번째 참가자를 탈락시키면 턴은 세 번째 참가자로 넘어간다.
        session.guess(first, second, str(second.secret))
        assert second.alive is False
        assert session.current_player is third
        assert session.get_targets(third) == [first]
        assert ("eliminated", second.name) in recorder.events

        # 세 번째 참가자가 기권하면 남은 첫 번째 참가자가 우승한다.
        session.give_up(third, GameSession.REASON_GIVE_UP)
        assert session.is_finished is True
        assert session.winner is first
        assert len(session.eliminated_players) == 2

    def test_two_alive_players_guess_correct_wins_immediately(self) -> None:
        players = [Player("하나"), Player("둘"), Player("셋")]
        session = MultiSession(players, rng=random.Random(3))
        for player, code in zip(players, ["123", "456", "789"]):
            session.set_secret(player, code)

        session.start_turns()
        first, second, third = session.turn_order

        session.give_up(first, GameSession.REASON_TIMEOUT)
        assert session.current_player is second

        session.guess(second, third, str(third.secret))
        assert session.is_finished is True
        assert session.winner is second

    def test_abort_during_setup_is_idempotent(self) -> None:
        p1, p2 = Player("유저1"), Player("유저2")
        recorder = EventRecorder()
        session = DuelSession([p1, p2])
        session.add_listener(recorder)

        session.abort()
        session.abort()

        assert session.phase is GamePhase.ABORTED
        assert session.is_aborted is True
        assert session.current_player is None
        assert recorder.events == [("aborted",)]

    

def make_players(count: int) -> list[Player]:
    """이름이 서로 다른 참가자를 count명 만든다."""
    return [Player(f"유저{index}") for index in range(1, count + 1)]


class TestSessionHierarchy:
    """추상 클래스와 모드별 하위 클래스의 상속 구조를 검증한다."""

    def test_abstract_sessions_cannot_be_instantiated(self) -> None:
        with pytest.raises(TypeError):
            GameSession(make_players(1))  # type: ignore[abstract]
        with pytest.raises(TypeError):
            PvpSession(make_players(2))  # type: ignore[abstract]

    @pytest.mark.parametrize(
        ("mode", "count", "expected_class"),
        [
            (GameMode.PVE, 1, PveSession),
            (GameMode.DUEL, 2, DuelSession),
            (GameMode.MULTI, 3, MultiSession),
        ],
    )
    def test_create_session_picks_class_by_mode(
        self,
        mode: GameMode,
        count: int,
        expected_class: type[GameSession],
    ) -> None:
        session = create_session(mode, make_players(count))

        assert type(session) is expected_class
        assert isinstance(session, GameSession)
        assert session.mode is mode
        assert session.phase is GamePhase.SETUP

    def test_pvp_modes_share_one_parent(self) -> None:
        assert issubclass(DuelSession, PvpSession)
        assert issubclass(MultiSession, PvpSession)
        assert not issubclass(PveSession, PvpSession)

    @pytest.mark.parametrize(
        ("session_class", "count"),
        [
            (PveSession, 2),
            (DuelSession, 1),
            (DuelSession, 3),
            (MultiSession, 2),
            (MultiSession, 6),
        ],
    )
    def test_each_mode_enforces_its_player_count(
        self,
        session_class: type[GameSession],
        count: int,
    ) -> None:
        with pytest.raises(InvalidInputException):
            session_class(make_players(count))

    def test_only_pve_has_computer_and_attempt_limit(self) -> None:
        pve = create_session(GameMode.PVE, make_players(1), rng=random.Random(5))
        duel = create_session(GameMode.DUEL, make_players(2))

        assert pve.computer is not None
        assert pve.computer.has_secret is True
        assert pve.remaining_attempts == 10
        assert duel.computer is None
        assert duel.remaining_attempts is None

    def test_create_session_rejects_computer_in_pvp(self) -> None:
        computer = Player.computer(SecretNumber.parse("472"))
        with pytest.raises(ValueError):
            create_session(GameMode.DUEL, make_players(2), computer=computer)

    def test_create_session_rejects_non_mode(self) -> None:
        with pytest.raises(TypeError):
            create_session("PVE", make_players(1))  # type: ignore[arg-type]

    def test_duel_does_not_announce_elimination_but_multi_does(self) -> None:
        duel_players = make_players(2)
        duel_recorder = EventRecorder()
        duel = DuelSession(duel_players, rng=random.Random(1))
        duel.add_listener(duel_recorder)
        for player in duel_players:
            duel.set_secret(player, "123")
        first = duel.start_turns()
        duel.guess(first, duel.get_targets(first)[0], "123")

        multi_players = make_players(3)
        multi_recorder = EventRecorder()
        multi = MultiSession(multi_players, rng=random.Random(1))
        multi.add_listener(multi_recorder)
        for player in multi_players:
            multi.set_secret(player, "123")
        attacker = multi.start_turns()
        multi.guess(attacker, multi.get_targets(attacker)[0], "123")

        assert duel.is_finished is True
        assert not [event for event in duel_recorder.events if event[0] == "eliminated"]
        assert multi.is_finished is False
        assert len([event for event in multi_recorder.events if event[0] == "eliminated"]) == 1
