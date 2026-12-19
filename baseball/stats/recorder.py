"""게임 종료 이벤트를 받아 전적을 저장하는 리스너 모듈."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from baseball.model.enums import GameMode
from baseball.model.listener import GameListener
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber
from baseball.model.session import GameSession


class ResultWriter(Protocol):
    """전적 저장소가 제공해야 하는 최소 인터페이스."""

    def record_result(
        self,
        mode: GameMode,
        players: Sequence[Player],
        winner: Player | None,
    ) -> object:
        """종료된 게임의 전적을 저장한다."""


class StatsRecorder(GameListener):
    """게임이 정상 종료되면 결과를 전적 저장소에 기록하는 리스너.

    콘솔 화면과 Discord 화면이 이 클래스 하나로 전적을 저장한다.
    무효 처리된 게임은 on_finished가 호출되지 않으므로 기록되지 않는다.
    화면 리스너보다 먼저 등록하면, 화면 리스너가 결과를 출력할 때 saved와 error로
    저장 성공 여부를 확인할 수 있다.
    """

    def __init__(self, session: GameSession, repository: ResultWriter) -> None:
        self._session: GameSession = session
        self._repository: ResultWriter = repository
        self._saved: bool = False
        self._error: Exception | None = None

    @property
    def saved(self) -> bool:
        """전적 저장에 성공했는지 반환한다."""
        return self._saved

    @property
    def error(self) -> Exception | None:
        """전적 저장 중 발생한 오류를 반환한다. 오류가 없으면 None이다."""
        return self._error

    def on_finished(
        self,
        winner: Player | None,
        answer: SecretNumber | None,
    ) -> None:
        """종료된 게임의 모드, 참가자, 승자를 저장소에 기록한다.

        저장에 실패해도 게임 종료 처리는 계속되어야 하므로 오류를 보관만 한다.
        """
        try:
            self._repository.record_result(
                self._session.mode,
                self._session.players,
                winner,
            )
        except (OSError, ValueError) as exc:
            self._saved = False
            self._error = exc
        else:
            self._saved = True
            self._error = None
