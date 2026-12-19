"""숫자야구 게임의 기본 규칙 상수를 정의하는 모듈."""

from __future__ import annotations

from typing import Final


class GameRules:
    """게임 전반에서 공통으로 참조하는 규칙 상수 모음."""

    DIGITS: Final[int] = 3             # 비밀·추측 숫자 자리 수
    MIN_DIGIT: Final[int] = 1          # 사용 가능한 최소 숫자
    MAX_DIGIT: Final[int] = 9          # 사용 가능한 최대 숫자
    PVE_MAX_ATTEMPTS: Final[int] = 10  # PvE 모드 최대 시도 횟수
    MIN_MULTI_PLAYERS: Final[int] = 3  # 다인 PvP 최소 인원
    MAX_PLAYERS: Final[int] = 5        # 다인 PvP 최대 인원
    NAME_MIN_LENGTH: Final[int] = 1    # 플레이어 이름 최소 길이
    NAME_MAX_LENGTH: Final[int] = 10   # 플레이어 이름 최대 길이
    TURN_SECONDS: Final[int] = 60      # 턴당 제한 시간(초)