"""Genericized single-writer lease with turn markers.

Genericized example inspired by the workflow; not the private system.

A writer takes an exclusive lease before a turn and releases it when the turn ends.
Allocation and expiry checks run under a short file lock so two writers cannot both
acquire the lease at once; the lease is advisory and does not fence writes. Turn
markers are created exclusively: a marker that already exists means the turn is a
replay and must not run again.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


class LeaseError(RuntimeError):
    """Base class for lease failures."""


class LeaseHeld(LeaseError):
    """Raised when another writer holds a live lease."""

    def __init__(self, holder: dict):
        self.holder = dict(holder)
        super().__init__(
            "lease held by {holder!r} on turn {turn}".format(
                holder=self.holder.get("holder"), turn=self.holder.get("turn")
            )
        )


class LeaseLost(LeaseError):
    """Raised when a release does not match the recorded holder token."""


class Lease:
    """Exclusive single-writer lease stored as a JSON metadata file."""

    def __init__(self, state_dir, ttl_seconds: float = 900.0) -> None:
        self.dir = Path(state_dir)
        self.lease_path = self.dir / "writer.lease"
        self.lock_path = self.dir / "writer.lock"
        self.ttl_seconds = float(ttl_seconds)
        self.held: dict | None = None

    @contextmanager
    def _guard(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _read_lease(self):
        try:
            data = json.loads(self.lease_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as exc:
            raise LeaseError(f"unreadable lease at {self.lease_path}: {exc}") from exc
        if not isinstance(data, dict) or "holder" not in data or "token" not in data:
            raise LeaseError(f"malformed lease at {self.lease_path}")
        return data

    def acquire(self, holder: str, turn: int) -> dict:
        if not isinstance(holder, str) or not holder:
            raise LeaseError("holder must be a non-empty string")
        if self.held is not None:
            raise LeaseError("this Lease object already holds a lease")
        with self._guard():
            existing = self._read_lease()
            now = time.time()
            if existing is not None:
                age = now - float(existing.get("acquired_at", 0.0))
                if age < self.ttl_seconds:
                    raise LeaseHeld(existing)
            meta = {
                "holder": holder,
                "turn": int(turn),
                "token": f"{holder}#turn-{int(turn)}#{os.urandom(4).hex()}",
                "acquired_at": now,
            }
            tmp = self.lease_path.with_name(self.lease_path.name + ".tmp")
            tmp.write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.lease_path)
            self.held = meta
            return dict(meta)

    def release(self) -> None:
        if self.held is None:
            raise LeaseError("this Lease object holds no lease")
        with self._guard():
            current = self._read_lease()
            if current is None or current.get("token") != self.held.get("token"):
                self.held = None
                raise LeaseLost("lease is no longer held by this token")
            self.lease_path.unlink()
            self.held = None

    def status(self):
        """Return the recorded lease with its expiry state, or None when free."""
        with self._guard():
            existing = self._read_lease()
            if existing is None:
                return None
            result = dict(existing)
            result["expired"] = (
                time.time() - float(existing.get("acquired_at", 0.0)) >= self.ttl_seconds
            )
            return result

    @contextmanager
    def hold(self, holder: str, turn: int):
        self.acquire(holder, turn)
        try:
            yield self.held
        finally:
            if self.held is not None:
                self.release()


class TurnMarkers:
    """Idempotent turn markers: a recorded turn is a replay, not a new run."""

    def __init__(self, state_dir) -> None:
        self.dir = Path(state_dir) / "turns"

    def path(self, holder: str, turn: int) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in holder)
        return self.dir / f"{safe}--turn-{int(turn):03d}.json"

    def start(self, holder: str, turn: int) -> dict:
        marker_path = self.path(holder, turn)
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker = {"holder": holder, "turn": int(turn), "started_at": time.time()}
        try:
            fd = os.open(marker_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                existing = json.loads(marker_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise LeaseError(f"unreadable turn marker {marker_path}: {exc}") from exc
            if not isinstance(existing, dict):
                raise LeaseError(f"malformed turn marker {marker_path}")
            existing["replay"] = True
            return existing
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(marker, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        marker["replay"] = False
        return marker
