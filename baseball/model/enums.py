"""숫자야구 게임의 모드 및 진행 상태 열거형을 정의하는 모듈."""

from __future__ import annotations

from enum import Enum

from baseball.model.rules import GameRules


class GameMode(Enum):
    """게임 모드와 인원 제한 규칙을 정의하는 열거형."""

    display_name: str
    min_players: int
    max_players: int

    DUEL = ("DUEL", "1:1 PvP", 2, 2)
    MULTI = ("MULTI", "다인 PvP", GameRules.MIN_MULTI_PLAYERS, GameRules.MAX_PLAYERS)
    PVE = ("PVE", "PvE", 1, 1)

    def __new__(
        cls,
        value: str,
        display_name: str,
        min_players: int,
        max_players: int,
    ) -> GameMode:
        member = object.__new__(cls)
        member._value_ = value
        member.display_name = display_name
        member.min_players = min_players
        member.max_players = max_players
        return member

    def is_valid_player_count(self, count: int) -> bool:
        """입력한 인원 수가 해당 모드의 허용 범위에 속하는지 반환한다."""
        if isinstance(count, bool) or not isinstance(count, int):
            return False
        return self.min_players <= count <= self.max_players


class GamePhase(Enum):
    """게임 세션의 진행 단계를 나타내는 열거형."""

    SETUP = "SETUP"        # 비밀 숫자 설정 단계
    PLAYING = "PLAYING"    # 턴 진행 단계
    FINISHED = "FINISHED"  # 정상 종료 상태
    ABORTED = "ABORTED"    # 중도 취소 및 무효 종료 상태