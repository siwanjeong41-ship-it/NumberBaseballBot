"""플레이어별 누적 전적 값 객체를 정의하는 모듈."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlayerStats:
    """단일 모드에서 특정 플레이어의 플레이 수, 승리 수, 승률을 보관하는 불변 객체.

    key는 전적을 구분하는 고유 값("discord:<사용자 ID>" 또는 "console:<닉네임>")이고,
    name은 화면에 보여 줄 이름이다. 이름이 바뀌어도 key가 같으면 같은 사람으로 집계한다.
    """

    key: str
    name: str
    plays: int = 0
    wins: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", self._clean_text(self.key, "전적 키"))
        object.__setattr__(self, "name", self._clean_text(self.name, "이름"))

        source, separator, identifier = self.key.partition(":")
        if not separator or not source.strip() or not identifier.strip():
            raise ValueError("전적 키는 '출처:식별자' 형식이어야 한다.")

        if (
            isinstance(self.plays, bool)
            or not isinstance(self.plays, int)
            or isinstance(self.wins, bool)
            or not isinstance(self.wins, int)
        ):
            raise ValueError("플레이 횟수와 승리 횟수는 정수여야 한다.")

        if self.plays < 0 or self.wins < 0:
            raise ValueError("플레이 횟수와 승리 횟수는 0 이상이어야 한다.")

        if self.wins > self.plays:
            raise ValueError(
                f"승리 횟수({self.wins})는 플레이 횟수({self.plays})를 초과할 수 없다."
            )

    @staticmethod
    def _clean_text(value: str, label: str) -> str:
        """앞뒤 공백을 제거한 문자열을 반환한다. 비어 있거나 줄바꿈이 있으면 거부한다."""
        if not isinstance(value, str):
            raise TypeError(f"{label} 값은 문자열이어야 한다.")

        trimmed = value.strip()
        if not trimmed:
            raise ValueError(f"{label} 값은 비워 둘 수 없다.")

        if "\n" in trimmed or "\r" in trimmed:
            raise ValueError(f"{label} 값에 줄바꿈 문자를 포함할 수 없다.")

        return trimmed

    @classmethod
    def empty(cls, key: str, name: str) -> PlayerStats:
        """플레이·승리 횟수가 모두 0인 초기 전적 객체를 생성한다."""
        return cls(key=key, name=name, plays=0, wins=0)

    def add_result(self, won: bool) -> PlayerStats:
        """게임 1판의 승패 결과를 반영한 새 PlayerStats 객체를 반환한다."""
        if not isinstance(won, bool):
            raise TypeError("won은 bool이어야 한다.")
        return PlayerStats(
            key=self.key,
            name=self.name,
            plays=self.plays + 1,
            wins=self.wins + (1 if won else 0),
        )

    @property
    def source(self) -> str:
        """전적 키의 출처 부분("discord" 또는 "console")을 반환한다."""
        return self.key.partition(":")[0]

    @property
    def win_rate(self) -> float:
        """승률(%)을 0.0~100.0 범위로 반환한다. 플레이 횟수가 0이면 0.0이다."""
        if self.plays == 0:
            return 0.0
        return (self.wins / self.plays) * 100.0

    @property
    def win_rate_text(self) -> str:
        """승률을 소수 첫째 자리 백분율 문자열로 반환한다."""
        return f"{self.win_rate:.1f}%"
