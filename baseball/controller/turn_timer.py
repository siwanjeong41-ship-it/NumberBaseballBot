"""제한 시간이 지나면 지정한 처리를 실행하는 비동기 타이머 모듈."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import time

TimeoutHandler = Callable[[int], Awaitable[None]]


class TurnTimer:
    """asyncio.Task로 제한 시간을 재는 타이머.

    start()를 부를 때마다 새 번호(token)가 매겨지고, 시간이 다 되면 그 번호를 넘겨
    on_timeout을 호출한다. 받는 쪽은 is_current()로 번호를 확인해, 그 사이에 이미
    끝났거나 다음으로 넘어간 턴의 시간 초과를 무시할 수 있다.
    """

    def __init__(self, on_timeout: TimeoutHandler) -> None:
        self._on_timeout: TimeoutHandler = on_timeout
        self._task: asyncio.Task[None] | None = None
        self._token: int = 0
        self._deadline: float | None = None

    @property
    def is_running(self) -> bool:
        """제한 시간을 재는 중인지 반환한다."""
        return self._task is not None

    @property
    def deadline_unix(self) -> int | None:
        """제한 시간이 끝나는 시각(유닉스 초)을 반환한다. 멈춘 상태면 None이다."""
        return None if self._deadline is None else int(self._deadline)

    def start(self, seconds: float) -> int:
        """이전 타이머를 멈추고 seconds초짜리 타이머를 새로 시작한다. 새 번호를 반환한다."""
        self.stop()
        token = self._token
        self._deadline = time.time() + seconds
        self._task = asyncio.create_task(self._run(seconds, token))
        return token

    def stop(self) -> None:
        """타이머를 멈춘다. 이전에 발급한 번호는 더 이상 유효하지 않다."""
        self._token += 1
        self._deadline = None
        task, self._task = self._task, None
        if task is not None:
            task.cancel()

    def is_current(self, token: int) -> bool:
        """token이 지금 유효한 타이머의 번호인지 반환한다."""
        return token == self._token

    async def _run(self, seconds: float, token: int) -> None:
        await asyncio.sleep(seconds)
        if token != self._token:
            return
        # 시간이 다 된 뒤에는 stop()이 지금 실행 중인 이 작업을 취소하지 않도록 먼저 비운다.
        self._task = None
        await self._on_timeout(token)
