"""도메인 기초 모듈(규칙, 열거형, 이름 검증, 판정 결과, 비밀 숫자) 단위 테스트."""

from __future__ import annotations

import random

import pytest

from baseball.model.enums import GameMode
from baseball.model.exceptions import InvalidInputException
from baseball.model.guess_result import GuessResult
from baseball.model.name_validator import NameValidator
from baseball.model.rules import GameRules
from baseball.model.secret_number import SecretNumber


class TestGameMode:
    """GameMode 열거형의 인원 수 검증 및 코드 복원 동작을 검증한다."""

    @pytest.mark.parametrize(
        ("mode", "count", "expected"),
        [
            (GameMode.DUEL, 1, False),
            (GameMode.DUEL, 2, True),
            (GameMode.DUEL, 3, False),
            (GameMode.MULTI, 2, False),
            (GameMode.MULTI, 3, True),
            (GameMode.MULTI, 5, True),
            (GameMode.MULTI, 6, False),
            (GameMode.PVE, 0, False),
            (GameMode.PVE, 1, True),
            (GameMode.PVE, 2, False),
        ],
    )
    def test_is_valid_player_count(
        self,
        mode: GameMode,
        count: int,
        expected: bool,
    ) -> None:
        assert mode.is_valid_player_count(count) is expected

    def test_rejects_bool_as_player_count(self) -> None:
        assert GameMode.PVE.is_valid_player_count(True) is False
        assert GameMode.DUEL.is_valid_player_count(False) is False

    def test_lookup_by_value(self) -> None:
        assert GameMode("DUEL") is GameMode.DUEL
        assert GameMode("MULTI") is GameMode.MULTI
        assert GameMode("PVE") is GameMode.PVE


class TestNameValidator:
    """NameValidator의 공백 제거, 길이 제한, 중복 차단, 쉼표 허용 규칙을 검증한다."""

    def test_trims_and_preserves_valid_names(self) -> None:
        result = NameValidator.validate([" 홍길동 ", "김철수", "이영희"])
        assert result == ["홍길동", "김철수", "이영희"]

    def test_allows_comma_and_max_length_name(self) -> None:
        max_len_name = "가" * GameRules.NAME_MAX_LENGTH
        result = NameValidator.validate(["홍,길동", max_len_name])
        assert result == ["홍,길동", max_len_name]

    @pytest.mark.parametrize(
        "invalid_names",
        [
            [],
            "홍길동",
            [""],
            ["   "],
            ["가" * (GameRules.NAME_MAX_LENGTH + 1)],
            ["철수", " 철수 "],
            ["영희", "민수", "영희"],
        ],
    )
    def test_raises_for_invalid_name_list(self, invalid_names: object) -> None:
        with pytest.raises(InvalidInputException):
            NameValidator.validate(invalid_names)  # type: ignore[arg-type]


class TestGuessResult:
    """GuessResult 불변 객체의 검증 및 문자열 포맷을 검증한다."""

    def test_out_result(self) -> None:
        result = GuessResult(0, 0)
        assert result.is_out is True
        assert result.is_correct is False
        assert str(result) == "OUT!!"

    def test_correct_result(self) -> None:
        result = GuessResult(3, 0)
        assert result.is_correct is True
        assert result.is_out is False
        assert str(result) == "3S 0B"

    def test_strike_and_ball_result(self) -> None:
        result = GuessResult(1, 2)
        assert result.is_correct is False
        assert result.is_out is False
        assert str(result) == "1S 2B"

    @pytest.mark.parametrize(
        ("strike", "ball"),
        [
            (-1, 0),
            (0, -1),
            (2, 2),
            (4, 0),
            (True, 0),
            (0, False),
        ],
    )
    def test_raises_for_invalid_counts(self, strike: int, ball: int) -> None:
        with pytest.raises(ValueError):
            GuessResult(strike, ball)


class TestSecretNumber:
    """SecretNumber 파싱, 무작위 생성, 스트라이크·볼 판정을 검증한다."""

    def test_parse_trims_valid_input(self) -> None:
        secret = SecretNumber.parse(" 472 ")
        assert secret.digits == (4, 7, 2)
        assert str(secret) == "472"

    @pytest.mark.parametrize(
        "raw_input",
        [
            "",
            "12",
            "1234",
            "120",
            "012",
            "112",
            "999",
            "12a",
            "1 2",
            "-12",
            "١٢٣",
        ],
    )
    def test_parse_raises_for_invalid_input(self, raw_input: str) -> None:
        with pytest.raises(InvalidInputException):
            SecretNumber.parse(raw_input)

    def test_random_is_reproducible_with_seeded_rng(self) -> None:
        first = SecretNumber.random(random.Random(42))
        second = SecretNumber.random(random.Random(42))
        assert first == second
        assert len(set(first.digits)) == GameRules.DIGITS

    @pytest.mark.parametrize(
        ("target", "guess", "expected_strike", "expected_ball", "expected_text"),
        [
            ("472", "472", 3, 0, "3S 0B"),
            ("472", "247", 0, 3, "0S 3B"),
            ("472", "427", 1, 2, "1S 2B"),
            ("472", "413", 1, 0, "1S 0B"),
            ("472", "135", 0, 0, "OUT!!"),
        ],
    )
    def test_judge_returns_expected_result(
        self,
        target: str,
        guess: str,
        expected_strike: int,
        expected_ball: int,
        expected_text: str,
    ) -> None:
        result = SecretNumber.parse(target).judge(SecretNumber.parse(guess))
        assert result == GuessResult(expected_strike, expected_ball)
        assert str(result) == expected_text