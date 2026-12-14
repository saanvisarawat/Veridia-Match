"""Short-lived memory of buyers who are asking RIGHT NOW, so separate API calls can be coordinated.

`match_many` coordinates buyers sent together. Real buyers do not arrive in one batch: they call
/match separately, seconds apart. If a request carries an explicit `label`, it is remembered here for
`ttl` seconds (default 15 minutes) and every labelled request is matched against the other live ones.

Rules that keep this honest:
  * Opt-in. No label = pure, stateless answer that never depends on anyone else.
  * The answer is a function of (this request + the set of live labelled requests), and the response
    lists exactly which other labels it was coordinated with, so it can be reproduced and explained.
  * Re-sending the same label REPLACES the old request (that is how "change of mind" works).
  * Memory only: a restart forgets everything, which is safe because nothing is reserved or locked.
Labels must be unique per buyer; two buyers using the same label would overwrite each other.
"""
from __future__ import annotations

import threading
import time

from .models import Requirement


class ActiveBook:
    def __init__(self, ttl: float = 900.0, cap: int = 20, clock=time.monotonic):
        self.ttl, self.cap, self.clock = ttl, cap, clock
        self._items: dict[str, tuple[float, Requirement]] = {}
        self._lock = threading.Lock()

    def _purge(self) -> None:
        now = self.clock()
        for k in [k for k, (exp, _) in self._items.items() if exp <= now]:
            del self._items[k]

    def submit(self, req: Requirement) -> list[Requirement]:
        """Remember `req` (replacing any older one with the same label); return every live request."""
        with self._lock:
            self._purge()
            self._items.pop(req.label, None)               # re-insert at the end = newest
            self._items[req.label] = (self.clock() + self.ttl, req)
            while len(self._items) > self.cap:              # drop the oldest
                del self._items[next(iter(self._items))]
            return [r for _, r in self._items.values()]

    def coordinate(self, req: Requirement, fn):
        """submit() and fn(live_requests) under one lock, so each answer is computed from a single,
        consistent snapshot. Two simultaneous buyers are therefore handled as if one arrived just
        before the other: the later one sees the earlier one; the earlier one sees the later one the
        next time it asks. (Nothing is reserved either way.)"""
        with self._lock:
            self._purge()
            self._items.pop(req.label, None)
            self._items[req.label] = (self.clock() + self.ttl, req)
            while len(self._items) > self.cap:
                del self._items[next(iter(self._items))]
            return fn([r for _, r in self._items.values()])

    def labels(self) -> list[str]:
        with self._lock:
            self._purge()
            return sorted(self._items)
