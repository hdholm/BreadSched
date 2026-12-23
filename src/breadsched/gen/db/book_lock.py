"""The single-writer lock beside a native book.

Only one process may open a book for writing. The writer creates ``<book>.lock``
exclusively and records its PID, host, and a random token, and on Linux the running
system's boot ID, the process's PID namespace, and when the process started. A lock
is stale, and is replaced, when its process is certainly gone (:func:`_owner_state`):
no such process on this system, a different process that was since given its number,
or a restart since. The host name alone does not decide it, because it can change
(with the network, say) while the computer stays the same.

When that cannot be told from here, because the lock is from another computer or a
sandbox, or cannot be read, it is never replaced unasked: ``BookLockedError`` names
the file, and :meth:`BookWriterLock.break_lock` removes it once a person says so.
Release removes the file only while it still holds this writer's token, so a lock
replaced by another writer is never removed.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .base import BookLockedError

__all__ = ["BookWriterLock"]

#: How much later than its lock a process must have started to be another process
#: given the same number: the system's clock may have been set since it booted.
_CLOCK_SLACK = 120.0


def _read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8").strip() or None
    except (OSError, ValueError):
        return None


def _boot_id() -> str | None:
    """An ID the running Linux system keeps until it restarts; None elsewhere."""
    return _read_text("/proc/sys/kernel/random/boot_id")


def _pid_namespace() -> str | None:
    """Which PIDs this process sees: a sandbox or container numbers its own."""
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return None


def _process_start(pid: int) -> int | None:
    """When ``pid`` started, in clock ticks since boot (Linux), else None."""
    text = _read_text(f"/proc/{pid}/stat")
    if text is None:
        return None
    try:
        # The command name, in parentheses, may itself hold spaces and parentheses.
        return int(text.rpartition(")")[2].split()[19])
    except (IndexError, ValueError):
        return None


def _boot_time() -> float | None:
    """When this Linux system started, as a file's time is given; None elsewhere."""
    for line in (_read_text("/proc/stat") or "").splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    return None


def _started_after(pid: int, written: float) -> bool:
    """Whether ``pid`` certainly started after ``written``, a file's time (Linux)."""
    if sys.platform == "win32":
        return False
    ticks, boot = _process_start(pid), _boot_time()
    if ticks is None or boot is None:
        return False
    return boot + ticks / os.sysconf("SC_CLK_TCK") > written + _CLOCK_SLACK


def _owner_state(lock: dict[str, Any], written: float) -> Literal["gone", "running", "unknown"]:
    """Whether the process that wrote ``lock``, at ``written``, still runs."""
    pid = lock.get("pid")
    if not isinstance(pid, int):
        return "unknown"
    same_host = lock.get("host") == socket.gethostname()
    boot, here = lock.get("boot"), _boot_id()
    if boot and here:
        if boot != here:
            # This computer has restarted since; a lock written after it started is
            # from another computer, even one of the same name.
            booted = _boot_time()
            restarted = booted is not None and written < booted + _CLOCK_SLACK
            return "gone" if same_host and restarted else "unknown"
        if lock.get("pid_namespace") != _pid_namespace():
            return "unknown"
    elif not same_host:
        return "unknown"
    if not BookWriterLock.pid_is_alive(pid):
        return "gone"
    started = lock.get("started")
    if started is not None:
        now = _process_start(pid)
        return "gone" if now is not None and now != started else "running"
    # Written before locks recorded when their process started.
    return "gone" if _started_after(pid, written) else "running"


@dataclass(slots=True)
class BookWriterLock:
    """A held writer lock; ``release`` gives it up."""

    path: Path
    token: str

    @staticmethod
    def lock_path(book: str) -> Path:
        resolved = Path(book).expanduser().resolve()
        return resolved.with_name(f"{resolved.name}.lock")

    @staticmethod
    def pid_is_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        if os.name == "nt":
            # ``os.kill(pid, 0)`` is a harmless existence probe on POSIX. On
            # Windows, however, signal value 0 is CTRL_C_EVENT and can interrupt
            # the process whose liveness we are trying to inspect. Query a process
            # handle instead and treat access-denied or unexpected errors
            # conservatively as evidence that the process may still be alive.
            import ctypes

            win_dll = getattr(ctypes, "WinDLL", None)
            if win_dll is None:  # pragma: no cover - defensive Windows fallback
                return True
            kernel32 = win_dll("kernel32", use_last_error=True)
            process_query_limited_information = 0x1000
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
            if handle:
                kernel32.CloseHandle(handle)
                return True
            error_invalid_parameter = 87
            get_last_error = getattr(ctypes, "get_last_error", lambda: 0)
            return get_last_error() != error_invalid_parameter
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return True
        return True

    @classmethod
    def acquire(cls, book: str) -> BookWriterLock | None:
        """Take the writer lock for ``book``; ``None`` for an in-memory book.

        Raises ``BookLockedError`` naming the owner and the lock file unless the
        lock there is certainly stale.
        """
        if book == ":memory:":
            return None
        lock_path = cls.lock_path(book)
        hostname = socket.gethostname()
        token = os.urandom(16).hex()
        payload = {
            "pid": os.getpid(),
            "host": hostname,
            "token": token,
            "book": str(Path(book).expanduser().resolve()),
            "boot": _boot_id(),
            "pid_namespace": _pid_namespace(),
            "started": _process_start(os.getpid()),
        }
        while True:
            try:
                fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                try:
                    content = lock_path.read_text(encoding="utf-8", errors="replace")
                    written = lock_path.stat().st_mtime
                except FileNotFoundError:
                    continue  # released meanwhile
                except OSError:
                    content, written = "", 0.0
                try:
                    existing = json.loads(content)
                except ValueError:
                    existing = {}
                if not isinstance(existing, dict):
                    existing = {}
                state = _owner_state(existing, written)
                if state == "gone":
                    cls.break_lock(lock_path, content)
                    continue
                owner_host = existing.get("host")
                owner_pid = existing.get("pid")
                owner = "another process"
                if owner_host and owner_pid:
                    owner = f"PID {owner_pid} on {owner_host}"
                message = (
                    f"book is already open for writing by {owner}; "
                    "close that writer or open this book read-only. "
                )
                message += (
                    f"Its lock file is {lock_path}"
                    if state == "running"
                    else "Whether that process still runs cannot be checked from here: if you "
                    f"are certain it does not, remove its lock file, {lock_path}"
                )
                raise BookLockedError(
                    message, lock_path, content, may_be_stale=state == "unknown"
                ) from None
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, sort_keys=True)
                    handle.flush()
                    os.fsync(handle.fileno())
                return cls(lock_path, token)

    @staticmethod
    def break_lock(lock_path: Path, content: str) -> bool:
        """Remove another writer's lock, if it still reads ``content``: a lock taken
        since is another writer's, and stays. Whether it is gone."""
        try:
            if lock_path.read_text(encoding="utf-8", errors="replace") != content:
                return False
            lock_path.unlink()
        except FileNotFoundError:
            pass
        return True

    def release(self) -> None:
        """Remove the lock file if it is still this writer's."""
        try:
            existing = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        if existing.get("token") != self.token:
            return
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
