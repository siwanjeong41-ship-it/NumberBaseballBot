"""숫자야구 추측 판정 결과를 표현하는 값 객체 모듈."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from baseball.model.rules import GameRules


@dataclass(frozen=True, slots=True)
class GuessResult:
    """스트라이크와 볼 개수를 보관하는 불변 판정 결과 객체."""

    OUT_TEXT: ClassVar[str] = "OUT!!"

    strike: int
    ball: int

    def __post_init__(self) -> None:
        if (
            isinstance(self.strike, bool)
            or not isinstance(self.strike, int)
            or isinstance(self.ball, bool)
            or not isinstance(self.ball, int)
        ):
            raise ValueError("스트라이크와 볼 개수는 정수여야 한다.")

        if (
            self.strike < 0
            or self.ball < 0
            or self.strike + self.ball > GameRules.DIGITS
        ):
            raise ValueError(
                f"스트라이크와 볼 범위가 올바르지 않다: {self.strike}S {self.ball}B"
            )

    @property
    def is_correct(self) -> bool:
        """모든 자리가 일치하는 정답(3S) 여부를 반환한다."""
        return self.strike == GameRules.DIGITS

    @property
    def is_out(self) -> bool:
        """스트라이크와 볼이 모두 0개인 아웃(OUT!!) 여부를 반환한다."""
        return self.strike == 0 and self.ball == 0

    def __str__(self) -> str:
        """판정 결과를 화면 출력용 문자열로 변환한다."""
        if self.is_out:
            return self.OUT_TEXT
        return f"{self.strike}S {self.ball}B"