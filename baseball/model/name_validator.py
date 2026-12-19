"""참가자 이름의 유효성을 검사하는 모듈."""

from __future__ import annotations

from collections.abc import Sequence

from baseball.model.exceptions import InvalidInputException
from baseball.model.rules import GameRules


class NameValidator:
    """참가자 이름의 공백 제거, 길이, 중복 여부를 검증한다."""

    @staticmethod
    def validate_single(name: str) -> str:
        """단일 이름의 앞뒤 공백을 제거하고 길이 규칙을 검증하여 반환한다."""
        if not isinstance(name, str):
            raise InvalidInputException("이름은 문자열이어야 한다.")

        trimmed = name.strip()
        if not trimmed:
            raise InvalidInputException("이름은 비워 둘 수 없다.")

        if len(trimmed) > GameRules.NAME_MAX_LENGTH:
            raise InvalidInputException(
                f"이름은 {GameRules.NAME_MIN_LENGTH}~{GameRules.NAME_MAX_LENGTH}자로 입력해야 한다."
            )

        return trimmed

    @staticmethod
    def validate(names: Sequence[str]) -> list[str]:
        """참가자 이름 목록을 검증하고 앞뒤 공백이 제거된 목록을 반환한다."""
        if isinstance(names, (str, bytes)) or not names:
            raise InvalidInputException("참가자 이름을 1명 이상 입력해야 한다.")

        validated: list[str] = []
        seen: set[str] = set()

        for raw_name in names:
            trimmed = NameValidator.validate_single(raw_name)
            if trimmed in seen:
                raise InvalidInputException(f"중복된 이름은 사용할 수 없다: {trimmed}")
            seen.add(trimmed)
            validated.append(trimmed)

        return validated