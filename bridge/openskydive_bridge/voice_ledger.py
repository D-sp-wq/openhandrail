"""Hourly voice budget shared by concurrent bridge processes."""
import json
import logging
import math
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


def lock_file(file) -> None:
    try:
        import fcntl
    except ImportError:
        import msvcrt

        # Lock the same byte even on an empty file or an append handle parked at EOF.
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        return
    fcntl.flock(file.fileno(), fcntl.LOCK_EX)  # let go when the file closes


class Ledger:
    """What cloud voice spent, one line per reply, on disk so the hourly cap holds across restarts and bridges.

    Each line keeps the wall time and this machine's monotonic time: within one boot the monotonic time decides how
    old a line is, so setting the clock does not forget spend; after a reboot the wall time does, and a clock set
    back counts the line as new. Lines are appended under a lock, so two bridges add up. A ledger that cannot be
    read counts as the cap reached for an hour (``BROKEN_USD``), then is written again."""

    BROKEN_USD = 1e9

    @staticmethod
    def _lock(file) -> None:
        lock_file(file)

    def __init__(self, path: Path | None, wall: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic):
        self._path, self._wall, self._mono = path, wall, mono
        # Without a path, every line; with one, the lines that could not be written: (wall, mono, usd). Spend that
        # was not written still counts here, so the cap holds while the disk refuses.
        self._mine: list[tuple[float, float, float]] = []

    def _entries(self) -> list[tuple[float, float, float]]:
        if self._path is None:
            return self._mine
        try:
            if not self._path.exists():
                return self._mine
            with open(self._path, "r+", encoding="utf-8") as file:
                self._lock(file)
                file.seek(0)
                try:
                    return self._parse(file.read()) + self._mine
                except (ValueError, KeyError, TypeError):
                    # Only replace malformed data while still holding the same lock.
                    at, mono = self._wall(), self._mono()
                    file.seek(0)
                    file.write(json.dumps({"at": at, "mono": mono, "usd": self.BROKEN_USD}) + "\n")
                    file.truncate()
                    return [(at, mono, self.BROKEN_USD)]
        except OSError:
            log.warning("Cloud voice spend ledger unavailable: counted as the cap reached")
            return [(self._wall(), self._mono(), self.BROKEN_USD)]

    @staticmethod
    def _parse(text: str) -> list[tuple[float, float, float]]:
        entries = []
        for line in text.splitlines():
            record = json.loads(line)
            try:
                entry = tuple(float(record[key]) for key in ("at", "mono", "usd"))
            except OverflowError as error:
                raise ValueError("invalid voice ledger value") from error
            if not all(math.isfinite(value) for value in entry) or entry[2] < 0:
                raise ValueError("invalid voice ledger value")
            entries.append(entry)
        return entries

    def _age(self, at: float, mono: float) -> float:
        now_mono = self._mono()
        if 0 <= now_mono - mono <= now_mono:  # the same boot: monotonic time, whatever the clock says
            return now_mono - mono
        return max(0.0, self._wall() - at)

    def _recent(self) -> list[tuple[float, float, float]]:
        return [e for e in self._entries() if self._age(e[0], e[1]) <= 3600]

    def _append(self, entry: tuple[float, float, float]) -> bool:
        if self._path is None:
            return False
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as file:  # never "w": that empties it before the lock
                self._lock(file)
                at, mono, usd = entry
                file.write(json.dumps({"at": at, "mono": mono, "usd": usd}) + "\n")
            return True
        except OSError as error:
            log.info("Cloud voice spend ledger not written: %s", type(error).__name__)
            return False

    def _prune(self) -> None:
        """Drops lines older than an hour: read, kept and written back under one lock, so a line another bridge adds
        meanwhile waits for the lock and is not written over."""
        try:
            with open(self._path, "a+", encoding="utf-8") as file:
                self._lock(file)
                file.seek(0)
                entries = self._parse(file.read())
                kept = [e for e in entries if self._age(e[0], e[1]) <= 3600]
                if len(kept) < len(entries):
                    file.truncate(0)
                    file.write("".join(json.dumps({"at": at, "mono": mono, "usd": usd}) + "\n" for at, mono, usd in kept))
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.info("Cloud voice spend ledger not pruned: %s", type(error).__name__)

    def add(self, usd: float) -> None:
        if not math.isfinite(usd) or usd < 0:
            usd = self.BROKEN_USD
        entry = (self._wall(), self._mono(), usd)
        if self._path is None:
            self._mine[:] = [*self._recent(), entry]
            return
        if not self._append(entry):
            self._mine[:] = [*(e for e in self._mine if self._age(e[0], e[1]) <= 3600), entry]
            return
        if len(self._entries()) > 200:  # old lines go now and then
            self._prune()

    def hour(self) -> float:
        return sum(usd for _, _, usd in self._recent())

    def reserve(self, usd: float, cap: float) -> bool:
        """Check and write together, before another bridge can reserve the same remaining budget."""
        if not math.isfinite(usd) or usd < 0 or math.isnan(cap):
            return False
        if self._path is None:
            if self.hour() + usd > cap:
                return False
            self.add(usd)
            return True
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a+", encoding="utf-8") as file:
                self._lock(file)
                file.seek(0)
                entries = self._parse(file.read()) + self._mine
                recent = sum(cost for at, mono, cost in entries if self._age(at, mono) <= 3600)
                if not recent + usd <= cap:
                    return False
                file.write(json.dumps({"at": self._wall(), "mono": self._mono(), "usd": usd}) + "\n")
        except (OSError, ValueError, KeyError, TypeError):
            return False
        if len(entries) > 200:
            self._prune()
        return True

    def dearest(self) -> float:
        """The most that one reply in the hour cost, from any bridge: what the next one may cost."""
        return max((usd for _, _, usd in self._recent()), default=0.0)
