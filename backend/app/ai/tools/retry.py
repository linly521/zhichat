"""Track consecutive argument-format failures independently of tool results."""

from threading import Lock


MAX_FORMAT_RETRIES = 2
_DEFAULT_THREAD_ID = "__no_thread__"


class ToolRetryTracker:
    """Maintain thread-safe, process-local failure counts for each tool/thread."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counts: dict[tuple[str, str], int] = {}

    @staticmethod
    def _key(thread_id: str | None, tool_name: str) -> tuple[str, str]:
        return (str(thread_id) if thread_id else _DEFAULT_THREAD_ID, tool_name)

    def record_format_error(self, thread_id: str | None, tool_name: str) -> int:
        """Increment the consecutive failure count and return its new value."""
        key = self._key(thread_id, tool_name)
        with self._lock:
            count = self._counts.get(key, 0) + 1
            self._counts[key] = count
            return count

    def get_count(self, thread_id: str | None, tool_name: str) -> int:
        """Read the failure count without changing retry eligibility."""
        key = self._key(thread_id, tool_name)
        with self._lock:
            return self._counts.get(key, 0)

    def reset(self, thread_id: str | None, tool_name: str) -> None:
        """Forget failures after a success or a normal business result."""
        key = self._key(thread_id, tool_name)
        with self._lock:
            self._counts.pop(key, None)

    def clear(self) -> None:
        """Forget every tool/thread count, primarily for isolated tests."""
        with self._lock:
            self._counts.clear()


retry_tracker = ToolRetryTracker()
