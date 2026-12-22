import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta


def timestamp(previous: str | None = None) -> str:
    """Создаёт монотонную временную метку версии."""
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    if previous:
        now = max(now, datetime.fromisoformat(previous) + timedelta(seconds=1))
    return now.strftime("%Y-%m-%d %H:%M:%S")


def wait_for(check: Callable[[], bool], message: str, *, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= deadline:
            raise RuntimeError(message)
        time.sleep(1)
