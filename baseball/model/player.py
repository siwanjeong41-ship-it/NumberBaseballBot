"""숫자야구 참가자 및 컴퓨터 플레이어 엔티티를 정의하는 모듈."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from baseball.model.name_validator import NameValidator
from baseball.model.secret_number import SecretNumber


@dataclass(eq=False)
class Player:
    """게임 참가자의 식별 정보, 비밀 숫자, 생존 상태를 관리하는 클래스."""

    COMPUTER_NAME: ClassVar[str] = "컴퓨터"

    name: str
    is_computer: bool = False
    user_id: int | None = None
    _secret: SecretNumber | None = field(default=None, init=False, repr=False)
    _alive: bool = field(default=True, init=False, repr=False)

    def __post_init__(self) -> None:
        self.name = NameValidator.validate_single(self.name)
        if not isinstance(self.is_computer, bool):
            raise TypeError("is_computer는 bool이어야 한다.")
        if self.user_id is not None and (
            isinstance(self.user_id, bool) or not isinstance(self.user_id, int)
        ):
            raise TypeError("user_id는 정수 또는 None이어야 한다.")

    @classmethod
    def computer(cls, secret: SecretNumber) -> Player:
        """PvE 모드용 컴퓨터 플레이어 인스턴스를 생성한다."""
        if not isinstance(secret, SecretNumber):
            raise TypeError("secret은 SecretNumber 객체여야 한다.")
        player = cls(name=cls.COMPUTER_NAME, is_computer=True)
        player.set_secret(secret)
        return player

    @property
    def secret(self) -> SecretNumber | None:
        """설정된 비밀 숫자를 반환한다. 미설정 시 None을 반환한다."""
        return self._secret

    @property
    def has_secret(self) -> bool:
        """비밀 숫자 설정 완료 여부를 반환한다."""
        return self._secret is not None

    @property
    def alive(self) -> bool:
        """생존 여부를 반환한다."""
        return self._alive

    def set_secret(self, secret: SecretNumber) -> None:
        """플레이어의 비밀 숫자를 설정한다."""
        if not isinstance(secret, SecretNumber):
            raise TypeError("secret은 SecretNumber 객체여야 한다.")
        self._secret = secret

    def eliminate(self) -> None:
        """플레이어를 탈락 상태로 변경한다."""
        self._alive = False

    def __str__(self) -> str:
        """화면 출력용 플레이어 이름을 반환한다."""
        return self.name

    def __repr__(self) -> str:
        """비밀 숫자를 노출하지 않는 디버그용 문자열을 반환한다."""
        return (
            f"Player(name={self.name!r}, is_computer={self.is_computer!r}, "
            f"user_id={self.user_id!r}, alive={self._alive!r})"
        )