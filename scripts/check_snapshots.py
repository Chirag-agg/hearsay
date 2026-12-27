"""A game must survive its serverless instance being replaced, through the real API routes.

Plays two questions, wipes this instance's FalkorDB, and carries on: same clock, same case board, and
the live event numbers continue. Also checks that an instance holding an older copy catches up.
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ.update(REPLAY="1", FALKORDB_EMBEDDED="1", SNAPSHOTS_IN_MEMORY="1",
                  FALKORDB_EMBEDDED_FILE=str(Path(tempfile.mkdtemp()) / "check.db"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import db, events, snapshots  # noqa: E402
from app.main import app  # noqa: E402


def lose_instance() -> None:
    for name in db.list_graphs():
        db.delete_graph(name)
    snapshots._have.clear()
    events._log.clear()
    events._next.clear()


with TestClient(app) as api:
    g = api.post("/games").json()["game_id"]

    def ask(who: str, question: str) -> dict:
        r = api.post(f"/games/{g}/ask", json={"villager_id": who, "question": question})
        assert r.status_code == 200, r.text
        return r.json()

    ask("bess", "Who was at the tavern last night?")
    first = snapshots._store().get(g)
    ask("elena", "Where were you between 21:00 and 22:00?")
    clock, board = api.get(f"/games/{g}").json(), api.get(f"/games/{g}/case").json()
    seen = api.get(f"/games/{g}/events").json()["events"]

    lose_instance()
    assert api.get(f"/games/{g}").json()["clock"] == clock["clock"]
    after = api.get(f"/games/{g}/case").json()
    assert sorted(n["id"] for n in after["nodes"]) == sorted(n["id"] for n in board["nodes"])
    assert len(after["links"]) == len(board["links"])
    assert api.get(f"/games/{g}/events").json()["events"] == seen
    third = ask("aldric", "When did Elena leave the chapel?")
    assert third["status"]["questions_asked"] == 3
    assert min(e["seq"] for e in third["events"]) == seen[-1]["seq"] + 1

    # an instance that last saw the game two questions ago
    current = snapshots._store().get(g)
    snapshots._store().set(g, first)
    lose_instance()
    snapshots.load(g)
    snapshots._store().set(g, current)
    assert api.get(f"/games/{g}").json()["questions_asked"] == 3

    assert api.get("/games/nosuchgame").status_code == 404
print("a game survives losing its instance")
