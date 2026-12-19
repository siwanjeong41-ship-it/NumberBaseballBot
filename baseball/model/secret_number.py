"""숫자야구의 비밀 숫자 및 추측 숫자 값 객체를 정의하는 모듈."""

from __future__ import annotations

from dataclasses import dataclass
import random as _random

from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.rules import GameRules


@dataclass(frozen=True, slots=True)
class SecretNumber:
    """중복 없는 3자리(1~9) 숫자를 보관하고 판정을 수행하는 불변 객체."""

    digits: tuple[int, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.digits, tuple):
            raise TypeError("digits는 tuple이어야 한다.")

        if len(self.digits) != GameRules.DIGITS:
            raise InvalidInputException(
                f"{GameRules.DIGITS}자리 숫자를 입력해야 한다."
            )

        for digit in self.digits:
            if isinstance(digit, bool) or not isinstance(digit, int):
                raise InvalidInputException(
                    f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 사이의 정수만 사용할 수 있다."
                )
            if not (GameRules.MIN_DIGIT <= digit <= GameRules.MAX_DIGIT):
                raise InvalidInputException(
                    f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 사이의 숫자만 입력할 수 있다."
                )

        if len(set(self.digits)) != GameRules.DIGITS:
            raise InvalidInputException("중복되지 않은 숫자를 입력해야 한다.")

    @classmethod
    def parse(cls, raw_input: str) -> SecretNumber:
        """입력 문자열을 검증하여 SecretNumber 객체로 변환한다.

        비밀 숫자 설정과 추측 숫자 입력 검증에 공통으로 사용한다.
        """
        if not isinstance(raw_input, str):
            raise InvalidInputException("숫자 문자열을 입력해야 한다.")

        trimmed = raw_input.strip()
        if len(trimmed) != GameRules.DIGITS:
            raise InvalidInputException(
                f"{GameRules.DIGITS}자리 숫자를 입력해야 한다."
            )

        if not (trimmed.isascii() and trimmed.isdigit()):
            raise InvalidInputException(
                f"{GameRules.MIN_DIGIT}~{GameRules.MAX_DIGIT} 사이의 숫자만 입력할 수 있다."
            )

        return cls(digits=tuple(int(ch) for ch in trimmed))

    @classmethod
    def random(cls, rng: _random.Random | None = None) -> SecretNumber:
        """중복 없는 무작위 3자리 비밀 숫자를 생성한다.

        테스트 재현성을 위해 Random 인스턴스를 선택적으로 주입받을 수 있다.
        """
        pool = range(GameRules.MIN_DIGIT, GameRules.MAX_DIGIT + 1)
        if rng is None:
            chosen = tuple(_random.sample(pool, GameRules.DIGITS))
        else:
            chosen = tuple(rng.sample(pool, GameRules.DIGITS))
        return cls(digits=chosen)

    def judge(self, guess: SecretNumber) -> GuessResult:
        """추측 숫자를 현재 비밀 숫자와 자리별로 비교해 판정 결과를 반환한다."""
        if not isinstance(guess, SecretNumber):
            raise TypeError("guess는 SecretNumber 객체여야 한다.")

        strike = sum(
            1
            for target_digit, guess_digit in zip(self.digits, guess.digits)
            if target_digit == guess_digit
        )
        matches = sum(1 for guess_digit in guess.digits if guess_digit in self.digits)
        ball = matches - strike
        return GuessResult(strike=strike, ball=ball)

    def __str__(self) -> str:
        """3자리 숫자를 문자열로 반환한다."""
        return "".join(str(digit) for digit in self.digits)