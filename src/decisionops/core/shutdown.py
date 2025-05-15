from __future__ import annotations

import asyncio
import threading
from time import monotonic


class ActiveRequestTracker:
    def __init__(self) -> None:
        self._active_requests = 0
        self._condition = threading.Condition()

    def request_started(self) -> None:
        with self._condition:
            self._active_requests += 1

    def request_finished(self) -> None:
        with self._condition:
            self._active_requests = max(0, self._active_requests - 1)
            if self._active_requests == 0:
                self._condition.notify_all()

    async def wait_until_idle(self, timeout_seconds: int) -> bool:
        return await asyncio.to_thread(self._wait_until_idle_sync, timeout_seconds)

    def _wait_until_idle_sync(self, timeout_seconds: int) -> bool:
        deadline = monotonic() + timeout_seconds
        with self._condition:
            while self._active_requests > 0:
                remaining_seconds = deadline - monotonic()
                if remaining_seconds <= 0:
                    return False
                self._condition.wait(timeout=remaining_seconds)
            return True
