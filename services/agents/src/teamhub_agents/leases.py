"""Thread leases: one run at a time per thread, however many workers read the queue.

Two workers that pick up two events for the same change ticket would otherwise run the Release
agent's graph on the same checkpoint at once, and post its card and review in either order. A
lease is taken on the checkpoint key (team, agent, thread) for the run and for delivering what it
produced. Different agents, or different threads, never wait for each other.

- :class:`MemoryLeases`: one process (local runs, tests).
- :class:`PostgresLeases`: a Postgres advisory lock per key on the worker's own connection. If a
  worker dies its connection closes and the lock goes with it, so nothing is left stuck.
"""

import hashlib
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol


class ThreadBusy(RuntimeError):
    """Another worker is running this thread. The event is left for redelivery."""


class Leases(Protocol):
    def acquire(self, key: str, wait: float) -> bool:
        """True once this worker holds ``key``; False if still held elsewhere after ``wait`` s."""
        ...

    def release(self, key: str) -> None: ...


@contextmanager
def held(leases: Leases, key: str, wait: float) -> Iterator[None]:
    """Hold ``key`` for the block, or raise :class:`ThreadBusy`."""
    if not leases.acquire(key, wait):
        raise ThreadBusy(key)
    try:
        yield
    finally:
        leases.release(key)


def lease_key(team: str, agent: str, thread_id: str) -> str:
    return f"{team}:{agent}:{thread_id}"  # the checkpoint key (dispatch.checkpoint_config)


class MemoryLeases:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def acquire(self, key: str, wait: float) -> bool:
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        return lock.acquire(timeout=wait) if wait > 0 else lock.acquire(blocking=False)

    def release(self, key: str) -> None:
        self._locks[key].release()


def _lock_id(key: str) -> int:
    # Advisory locks take a signed 64-bit number. A collision only makes two threads take turns.
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)


class PostgresLeases:
    """Needs psycopg (``teamhub-agents[aws]``). Keep one instance per worker process."""

    POLL = 0.25

    def __init__(self, conninfo: str) -> None:
        import psycopg  # noqa: PLC0415 - optional dependency

        self.conn = psycopg.connect(conninfo, autocommit=True)

    def acquire(self, key: str, wait: float) -> bool:
        deadline = time.monotonic() + wait
        while True:
            row = self.conn.execute("SELECT pg_try_advisory_lock(%s)", (_lock_id(key),)).fetchone()
            if row and row[0]:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.POLL)

    def release(self, key: str) -> None:
        self.conn.execute("SELECT pg_advisory_unlock(%s)", (_lock_id(key),))
