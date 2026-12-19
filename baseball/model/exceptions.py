"""숫자야구 도메인 계층에서 사용하는 사용자 정의 예외 모듈."""

from __future__ import annotations


class InvalidInputException(ValueError):
    """숫자 형식, 이름, 인원 수 등 사용자 입력 검증 실패 시 발생하는 예외."""