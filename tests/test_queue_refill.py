"""An empty queue must not stop the channel.

The queue was deliberately a person's job: a channel that queued its own
suggestions is closer to the mass-produced output YouTube's policy
names, and that reasoning still holds for choosing what to make.

It stopped being the right trade on 2026-12-08, when the queue reached
zero and the channel published nothing for six days across eleven failed
runs -- while the proposer wrote a fresh candidates file on every one of
those days. A gate that stops the channel for a week is not oversight.
"""

from __future__ import annotations

import pytest

from pipeline import queue

CANDIDATES = """# Story candidates

Proposed 2026-12-13 01:20 UTC. Nothing here is queued.

## Candidates

- The Tortoise and the Geese — Panchatantra, scored 88. Carried away.
- The Jackal and the King — Hitopadesha, scored 85. A courtier's trick.
- The Crow and the Pitcher — Aesop, scored 79. Pebbles raise the water.
- The Blue Jackal — Panchatantra, scored 70. Already made, must not recur.
Here is some prose that is not a candidate at all.
- Title | Collection | Score | Why
"""


@pytest.fixture
def stories(tmp_path, monkeypatch):
    cand = tmp_path / "CANDIDATES.md"
    cand.write_text(CANDIDATES, encoding="utf-8")
    monkeypatch.setattr(queue, "CANDIDATES_FILE", cand)
    q = tmp_path / "QUEUE.md"
    q.write_text("# Story queue\n\n- The Blue Jackal\n", encoding="utf-8")
    monkeypatch.setattr(queue, "QUEUE_FILE", q)
    return q


def test_candidates_are_read_best_first(stories):
    rows = queue.proposed()
    assert [t for t, _s, _n in rows][:3] == [
        "The Tortoise and the Geese",
        "The Jackal and the King",
        "The Crow and the Pitcher",
    ]
    assert all(isinstance(n, int) for _t, _s, n in rows)


def test_prose_and_table_headers_are_not_stories(stories):
    titles = [t for t, _s, _n in queue.proposed()]
    assert not any("prose" in t.lower() for t in titles)
    assert "Title" not in titles


def test_refill_adds_the_best_unmade_titles(stories):
    added = queue.refill(want=2)
    assert added == ["The Tortoise and the Geese", "The Jackal and the King"]
    assert queue.next_title() == "The Blue Jackal", (
        "refill appends; it must not reorder a person's own list"
    )
    assert "- The Tortoise and the Geese" in stories.read_text()


def test_a_title_already_in_the_queue_is_never_added_twice(stories):
    queue.refill(want=9)
    assert queue.titles().count("The Blue Jackal") == 1


def test_refill_leaves_what_a_person_wrote_alone(stories):
    before = stories.read_text(encoding="utf-8")
    queue.refill(want=3)
    after = stories.read_text(encoding="utf-8")
    assert after.startswith(before.rstrip("\n")), (
        "the queue file is someone's working document; only append"
    )


def test_nothing_to_add_is_reported_not_silently_ignored(tmp_path,
                                                         monkeypatch):
    empty = tmp_path / "none.md"
    empty.write_text("# Story candidates\n\n## Candidates\n", encoding="utf-8")
    monkeypatch.setattr(queue, "CANDIDATES_FILE", empty)
    q = tmp_path / "QUEUE.md"
    q.write_text("# Story queue\n", encoding="utf-8")
    monkeypatch.setattr(queue, "QUEUE_FILE", q)

    said = []

    class Log:
        def warning(self, msg):
            said.append(msg)

    assert queue.refill(log=Log()) == []
    assert said and "a person has to put titles" in said[0]


def test_a_missing_candidates_file_is_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "CANDIDATES_FILE", tmp_path / "absent.md")
    assert queue.proposed() == []


def test_the_owner_can_prefer_the_outage(monkeypatch):
    monkeypatch.delenv("QUEUE_AUTOFILL", raising=False)
    assert queue.autofill() is True, "an empty queue must not stop the channel"
    for off in ("0", "false", "no", "off"):
        monkeypatch.setenv("QUEUE_AUTOFILL", off)
        assert queue.autofill() is False


def test_the_autopilot_refills_before_it_gives_up():
    """The workflow, not just the library: the six-day outage was a
    `raise SystemExit(1)` that ran before anything could refill."""
    from pathlib import Path

    workflow = Path(".github/workflows/autopilot.yml").read_text(
        encoding="utf-8")
    pick = workflow[workflow.index("id: pick"):]
    pick = pick[:pick.index("- name: Write it")]
    assert "queue.autofill()" in pick
    assert "queue.refill(" in pick
    assert pick.index("queue.refill(") < pick.index("::error::"), (
        "it must try to refill before reporting an empty queue"
    )
    assert "QUEUE_AUTOFILL:" in workflow, "the flag has to reach the runner"
