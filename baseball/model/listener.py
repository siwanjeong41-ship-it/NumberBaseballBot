"""게임 세션 이벤트를 외부 계층에 전달하는 리스너 인터페이스 모듈."""

from __future__ import annotations

from abc import ABC

from baseball.model.guess_result import GuessResult
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber


class GameListener(ABC):
    """GameSession의 상태 변화를 수신하는 콜백 인터페이스.

    하위 클래스(콘솔 UI, Discord 컨트롤러 등)는 필요한 이벤트 메서드만 선택적으로 오버라이드한다.
    """

    def on_turn_order_decided(self, order: tuple[Player, ...]) -> None:
        """랜덤 턴 순서가 확정되었을 때 호출된다."""

    def on_turn_started(self, player: Player) -> None:
        """새로운 턴이 시작될 때 호출된다."""

    def on_guess_judged(
        self,
        attacker: Player,
        target: Player,
        guess: SecretNumber,
        result: GuessResult,
        remaining_attempts: int | None,
    ) -> None:
        """추측 숫자의 판정이 완료되었을 때 호출된다.

        remaining_attempts는 PvE 모드에서만 남은 시도 횟수가 전달되고 PvP 모드에서는 None이 전달된다.
        """

    def on_eliminated(self, player: Player) -> None:
        """다인 PvP 모드에서 3스트라이크 판정으로 참가자가 탈락했을 때 호출된다."""

    def on_gave_up(self, player: Player, reason: str) -> None:
        """참가자가 기권하거나 제한 시간을 초과했을 때 호출된다."""

    def on_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        """게임이 정상 종료되었을 때 호출된다.

        PvE 실패 시 winner는 None이며 answer에 컴퓨터의 비밀 숫자가 전달된다.
        """

    def on_aborted(self) -> None:
        """게임이 무효 처리되어 중도 종료되었을 때 호출된다."""