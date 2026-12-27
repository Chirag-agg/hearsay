"""Carries games between serverless instances when FalkorDB runs embedded (see db.embedded).

An instance can be replaced at any moment and its graphs go with it. After every change the game's
13 graphs (about 85 KB compressed) are saved to Vercel's Runtime Cache, and an instance that doesn't
have the game, or has an older copy, loads it from there. With a FalkorDB server none of this runs.
"""

import base64
import logging
import os
import threading
import time
import zlib
from collections import defaultdict
from functools import cache

from app import db, events

log = logging.getLogger("hearsay.snapshots")
KEEP_S = 24 * 3600
_have: dict[str, int] = {}  # game -> version of the copy on this instance
_locks: dict[str, threading.RLock] = defaultdict(threading.RLock)


def enabled() -> bool:
    return db.embedded() and bool(os.getenv("VERCEL") or os.getenv("SNAPSHOTS_IN_MEMORY"))


@cache
def _store():
    from vercel.cache import RuntimeCache

    return RuntimeCache(namespace="hearsay")


def _redis():
    return db.client().client


def lock(g: str) -> threading.RLock:
    """Held for a whole change, so a snapshot is never taken halfway through one."""
    return _locks[g]


def save(g: str) -> None:
    if not enabled():
        return
    from app import games

    graphs = {name: base64.b64encode(zlib.compress(_redis().dump(name))).decode() for name in db.game(g).all()}
    version = _have.get(g, 0) + 1
    _store().set(g, {"version": version, "graphs": graphs, "game": games.touch(g), "events": events.export(g)},
                 {"ttl": KEEP_S})
    _store().set(f"{g}-version", version, {"ttl": KEEP_S})
    _have[g] = version


def load(g: str) -> None:
    """Bring this instance's copy up to date. Does nothing when it already is."""
    if not enabled():
        return
    latest = _store().get(f"{g}-version")
    if latest is None or latest <= _have.get(g, 0):
        return
    with lock(g):
        if latest <= _have.get(g, 0):
            return
        snap = _store().get(g)
        if not snap:
            return
        from app import games

        started = time.perf_counter()
        for name, data in snap["graphs"].items():
            _redis().restore(name, 0, zlib.decompress(base64.b64decode(data)), replace=True)
        games.adopt(snap["game"])
        events.adopt(g, snap["events"])
        _have[g] = snap["version"]
        log.info("restored game %s version %s in %.0f ms", g, snap["version"], (time.perf_counter() - started) * 1000)
