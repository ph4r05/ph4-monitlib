import time
import typing
from collections import deque
from typing import Optional


class FlakinessDetector:
    def __init__(self, history_seconds: int, max_flips: int):
        self.history_seconds = history_seconds
        self.max_flips = max_flips
        self.history: typing.Deque[typing.Tuple[float, str]] = deque()
        self.current_state: Optional[str] = None
        self._is_flaky = False

    def on_state_change(self, new_state: str) -> typing.Tuple[bool, bool]:
        now = time.time()
        if new_state == self.current_state:
            return self._is_flaky, False

        self.current_state = new_state
        self.history.append((now, new_state))

        # Remove old events
        while self.history and now - self.history[0][0] > self.history_seconds:
            self.history.popleft()

        flip_count = sum(1 for i in range(1, len(self.history)) if self.history[i][1] != self.history[i - 1][1])

        was_flaky = self._is_flaky
        self._is_flaky = flip_count > self.max_flips
        return self._is_flaky, self._is_flaky != was_flaky


class FlapFilter:
    """Decides which state changes to report, separately for each key (e.g., a connection).

    More than max_changes in window seconds: the key is flapping and its changes are not reported any more, until it
    keeps one state for settle seconds.
    """

    CHANGED = "changed"
    FLAPPING = "flapping"
    SETTLED = "settled"

    def __init__(self, max_changes: int = 5, window: float = 60 * 60, settle: float = 15 * 60):
        self.max_changes = max_changes
        self.window = window
        self.settle = settle
        self._states: typing.Dict[str, str] = {}
        self._changes: typing.Dict[str, typing.Deque[float]] = {}  # times of the recent changes
        self._flapping: typing.Dict[str, int] = {}  # number of changes, including those before it was detected

    def update(self, key: str, state: str, now: Optional[float] = None) -> Optional[str]:
        """Call on each check. Returns what to report: CHANGED, FLAPPING, SETTLED or None."""
        now = time.time() if now is None else now
        if key not in self._states:
            self._states[key] = state
            self._changes[key] = deque()
            return self.CHANGED

        changes = self._changes[key]
        if state == self._states[key]:
            if key in self._flapping and now - changes[-1] >= self.settle:
                del self._flapping[key]
                changes.clear()
                return self.SETTLED
            return None

        self._states[key] = state
        changes.append(now)
        if key in self._flapping:
            self._flapping[key] += 1
            while len(changes) > 1:
                changes.popleft()
            return None

        while now - changes[0] > self.window:
            changes.popleft()
        if len(changes) > self.max_changes:
            self._flapping[key] = len(changes)
            return self.FLAPPING
        return self.CHANGED

    def is_flapping(self, key: str) -> bool:
        return key in self._flapping

    def change_count(self, key: str) -> int:
        """Changes since the flapping started, 0 if the key is not flapping"""
        return self._flapping.get(key, 0)
