"""asyncio 기반 턴 제한 시간 타이머 모듈."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import math
import time

from baseball.model.rules import GameRules

TimeoutCallback = Callable[[int], Awaitable[None]]


class TurnTimer:
    """단일 게임 턴의 제한 시간을 비동기 태스크로 관리한다.

    세대 번호(token)를 부여하여 타임아웃 직전의 정상 입력과
    지연된 타임아웃 콜백이 충돌하는 경쟁 상태를 방지한다.
    """

    def __init__(
        self,
        on_timeout: TimeoutCallback,
        *,
        duration: float = GameRules.TURN_SECONDS,
    ) -> None:
        """타임아웃 콜백과 제한 시간(초)을 지정해 타이머를 초기화한다."""
        if not callable(on_timeout):
            raise TypeError("on_timeout은 호출 가능한 비동기 함수여야 한다.")
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            raise TypeError("duration은 숫자여야 한다.")
        if duration <= 0:
            raise ValueError("duration은 0보다 커야 한다.")

        self._on_timeout: TimeoutCallback = on_timeout
        self._duration: float = float(duration)
        self._generation: int = 0
        self._task: asyncio.Task[None] | None = None
        self._deadline_monotonic: float | None = None
        self._deadline_unix: int | None = None
        self._paused: bool = False
        self._remaining_on_pause: float | None = None

    @property
    def duration(self) -> float:
        """설정된 기본 턴 제한 시간(초)을 반환한다."""
        return self._duration

    @property
    def generation(self) -> int:
        """현재 타이머 세대 번호(token)를 반환한다."""
        return self._generation

    @property
    def is_running(self) -> bool:
        """일시정지가 아닌 활성 카운트다운 여부를 반환한다."""
        return self._task is not None and not self._task.done() and not self._paused

    @property
    def is_paused(self) -> bool:
        """타이머의 일시정지 여부를 반환한다."""
        return self._paused

    @property
    def deadline_unix(self) -> int | None:
        """현재 턴 종료 시각의 Unix 타임스탬프를 반환한다.

        Discord Embed의 실시간 카운트다운 포맷(<t:deadline_unix:R>)에 사용한다.
        """
        return self._deadline_unix

    @property
    def remaining_seconds(self) -> float:
        """현재 남은 제한 시간(초)을 반환한다."""
        if self._paused and self._remaining_on_pause is not None:
            return self._remaining_on_pause
        if self._deadline_monotonic is None:
            return 0.0
        return max(0.0, self._deadline_monotonic - time.monotonic())

    def is_current_token(self, token: int) -> bool:
        """전달된 세대 번호가 현재 활성 세대와 일치하는지 확인한다."""
        return token == self._generation and not self._paused

    def start(self, duration: float | None = None) -> int:
        """기존 타이머를 중지하고 새 세대 타이머를 시작하여 세대 번호를 반환한다."""
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, (int, float)):
                raise TypeError("duration은 숫자여야 한다.")
            if duration <= 0:
                raise ValueError("duration은 0보다 커야 한다.")
            wait_seconds = float(duration)
        else:
            wait_seconds = self._duration

        self.stop()
        self._paused = False
        self._remaining_on_pause = None
        token = self._generation
        self._schedule(token, wait_seconds)
        return token

    def restart(self) -> int:
        """기본 제한 시간으로 타이머를 다시 시작한다."""
        return self.start(self._duration)

    def stop(self) -> None:
        """진행 중인 타이머를 즉시 중지하고 기존 세대 번호를 무효화한다."""
        self._generation += 1
        self._paused = False
        self._remaining_on_pause = None
        self._deadline_monotonic = None
        self._deadline_unix = None
        self._cancel_task()

    def pause(self) -> None:
        """실행 중인 타이머를 일시정지하고 남은 시간을 보존한다."""
        if not self.is_running:
            return
        self._remaining_on_pause = self.remaining_seconds
        self._generation += 1
        self._paused = True
        self._deadline_monotonic = None
        self._deadline_unix = None
        self._cancel_task()

    def resume(self) -> int | None:
        """일시정지된 타이머를 남은 시간으로 재개하고 새 세대 번호를 반환한다."""
        if not self._paused or self._remaining_on_pause is None:
            return None
        remaining = max(0.0, self._remaining_on_pause)
        self._paused = False
        self._remaining_on_pause = None
        self._generation += 1
        token = self._generation
        self._schedule(token, remaining)
        return token

    def _schedule(self, token: int, wait_seconds: float) -> None:
        now_monotonic = time.monotonic()
        self._deadline_monotonic = now_monotonic + wait_seconds
        self._deadline_unix = math.ceil(time.time() + wait_seconds)
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._run(token, wait_seconds))

    def _cancel_task(self) -> None:
        task = self._task
        self._task = None
        if task is None or task.done():
            return
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        if task is not current:
            task.cancel()

    async def _run(self, token: int, wait_seconds: float) -> None:
        try:
            await asyncio.sleep(wait_seconds)
        except asyncio.CancelledError:
            return

        if token != self._generation or self._paused:
            return

        self._task = None
        self._deadline_monotonic = None
        self._deadline_unix = None
        await self._on_timeout(token)