"""플레이어별 누적 전적 값 객체를 정의하는 모듈."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlayerStats:
    """단일 모드에서 특정 플레이어의 플레이 수, 승리 수, 승률을 보관하는 불변 객체."""

    name: str
    plays: int = 0
    wins: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise TypeError("이름은 문자열이어야 한다.")

        trimmed = self.name.strip()
        if not trimmed:
            raise ValueError("이름은 비워 둘 수 없다.")

        if "\n" in trimmed or "\r" in trimmed:
            raise ValueError("이름에 줄바꿈 문자를 포함할 수 없다.")

        object.__setattr__(self, "name", trimmed)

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

    @classmethod
    def empty(cls, name: str) -> PlayerStats:
        """플레이·승리 횟수가 모두 0인 초기 전적 객체를 생성한다."""
        return cls(name=name, plays=0, wins=0)

    def add_result(self, won: bool) -> PlayerStats:
        """게임 1판의 승패 결과를 반영한 새 PlayerStats 객체를 반환한다."""
        if not isinstance(won, bool):
            raise TypeError("won은 bool이어야 한다.")
        return PlayerStats(
            name=self.name,
            plays=self.plays + 1,
            wins=self.wins + (1 if won else 0),
        )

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