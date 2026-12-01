"""Automatic publishing, and the line it must not cross."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from pipeline import schedule
from pipeline.config import CHANNEL_TZ
from pipeline.dashboard import Panel, standing_of
from pipeline.errors import GateError, PipelineError
from pipeline.manifest import PUBLISH_MODES, Manifest


def approved(mode="manual", published=False, after=None) -> Manifest:
    m = Manifest.new("x", recipe="r", profile="trading", voice="v")
    m.pass_gate_1()
    m.pass_gate_2()
    m.publish_mode = mode
    m.publish_after = after
    if published:
        m.published_at = "2026-11-04T00:00:00Z"
    return m


# ---- slots ------------------------------------------------------------


def test_the_next_slot_is_the_next_one_today():
    """Read from the configuration rather than restating it.

    These hardcoded 08:30 and 19:30, so moving the channel to 07:00 and
    18:00 failed two tests that were not about the change -- and would
    have failed again at the next change, for the same non-reason.
    """
    from pipeline.config import PUBLISH_SLOTS

    first_hour, first_minute = PUBLISH_SLOTS[0]
    before_first = datetime.fromisoformat(
        "2026-11-04 00:30").replace(tzinfo=CHANNEL_TZ)
    assert schedule.next_slot(before_first).hour == first_hour
    assert schedule.next_slot(before_first).minute == first_minute

    just_after_first = datetime.fromisoformat("2026-11-04 00:00").replace(
        tzinfo=CHANNEL_TZ, hour=first_hour, minute=first_minute) \
        + timedelta(minutes=1)
    assert schedule.next_slot(just_after_first).hour == PUBLISH_SLOTS[1][0]


def test_after_the_last_slot_it_rolls_to_tomorrow():
    from pipeline.config import PUBLISH_SLOTS

    last_hour, last_minute = PUBLISH_SLOTS[-1]
    now = datetime.fromisoformat("2026-11-04 00:00").replace(
        tzinfo=CHANNEL_TZ, hour=last_hour, minute=last_minute) \
        + timedelta(minutes=1)
    assert schedule.next_slot(now).day == 5


def test_a_time_that_has_passed_is_due():
    past = (datetime.now(CHANNEL_TZ) - timedelta(hours=1)).isoformat()
    assert schedule.is_due(past)


def test_a_future_time_is_not_due():
    ahead = (datetime.now(CHANNEL_TZ) + timedelta(hours=2)).isoformat()
    assert not schedule.is_due(ahead)


def test_no_time_at_all_is_due_now():
    """An episode marked for automatic publishing must not sit forever."""
    assert schedule.is_due(None)


def test_an_unparseable_time_is_due_rather_than_stuck():
    assert schedule.is_due("not a date")


# ---- what gets picked up ----------------------------------------------


def test_manual_is_never_picked_up():
    assert schedule.due_episodes([approved("manual")]) == []


def test_on_approval_is_picked_up_immediately():
    assert len(schedule.due_episodes([approved("on_approval")])) == 1


def test_at_slot_waits_for_its_time():
    ahead = (datetime.now(CHANNEL_TZ) + timedelta(hours=2)).isoformat()
    assert schedule.due_episodes([approved("at_slot", after=ahead)]) == []
    past = (datetime.now(CHANNEL_TZ) - timedelta(minutes=1)).isoformat()
    assert len(schedule.due_episodes([approved("at_slot", after=past)])) == 1


def test_an_unapproved_episode_is_never_picked_up():
    """The line: a timer posts what a person approved, and nothing else."""
    m = Manifest.new("x", recipe="r", profile="trading", voice="v")
    m.publish_mode = "on_approval"
    assert m.approved_at is None
    assert schedule.due_episodes([m]) == []


def test_an_already_published_episode_is_not_republished():
    assert schedule.due_episodes([approved("on_approval", published=True)]) == []


# ---- the gate still holds ---------------------------------------------


def test_automatic_publishing_cannot_clear_a_gate(monkeypatch, tmp_path):
    """Whatever the publish mode, a scheduled run may not approve."""
    from pipeline import gates
    from pipeline.manifest import Episode

    ep = Episode("x", tmp_path)
    ep.ensure_dirs()
    m = Manifest.new("x", recipe="r", profile="trading", voice="v")
    m.publish_mode = "on_approval"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    with pytest.raises(GateError, match="human decision"):
        gates.approve_gate_2(ep, m)
    assert m.gate_2_passed_at is None


def test_every_mode_is_known():
    assert set(PUBLISH_MODES) == {"manual", "on_approval", "at_slot"}


def test_the_panel_refuses_an_unknown_mode(tmp_path):
    panel = Panel(tmp_path, None)
    with pytest.raises(PipelineError, match="unknown publish mode"):
        panel.set_publish_mode("x", "whenever")


def test_an_approved_episode_shows_as_ready_to_publish():
    summary = {"stages": {}, "published": False, "gate_1": True,
               "gate_2": True, "gate_1_blockers": [], "gate_2_blockers": []}
    assert standing_of(summary, False).label == "ready to publish"


# ---- let YouTube do the timing ----------------------------------------
#
# A runner cannot be relied on to start at a particular minute: GitHub
# ran these schedules five to ten hours late this month. An upload can
# carry the moment it should go live, and YouTube releases it then
# whether anything of ours is running or not.


class _Manifest:
    publish_after = ""


def test_a_public_channel_schedules_by_default(monkeypatch):
    """On by default since the owner turned it on. A runner's start
    time stops deciding when a video appears."""
    from pipeline.stages import upload

    monkeypatch.delenv("YOUTUBE_SCHEDULE", raising=False)
    monkeypatch.setenv("YOUTUBE_PRIVACY", "public")
    assert upload.release_at(_Manifest()).endswith("Z")


def test_it_can_be_turned_off_without_a_deploy(monkeypatch):
    """A repository variable is the fastest way to undo this if a
    release time ever misbehaves."""
    from pipeline.stages import upload

    monkeypatch.setenv("YOUTUBE_SCHEDULE", "0")
    monkeypatch.setenv("YOUTUBE_PRIVACY", "public")
    assert upload.release_at(_Manifest()) == ""


def test_a_private_channel_is_never_given_a_release_time(monkeypatch):
    """publishAt on something meant to stay private would publish it."""
    from pipeline.stages import upload

    monkeypatch.delenv("YOUTUBE_SCHEDULE", raising=False)
    monkeypatch.setenv("YOUTUBE_PRIVACY", "private")
    assert upload.release_at(_Manifest()) == ""


def test_the_release_time_is_the_next_free_slot(monkeypatch):
    import datetime as dt

    from pipeline.stages import upload

    monkeypatch.setenv("YOUTUBE_SCHEDULE", "1")
    monkeypatch.setenv("YOUTUBE_PRIVACY", "public")
    monkeypatch.setenv("PUBLISH_SLOTS", "07:00,18:00")
    when = upload.release_at(_Manifest())
    assert when.endswith("Z"), "YouTube wants RFC3339 in UTC"
    parsed = dt.datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ")
    assert parsed.minute in (0, 30)
    assert parsed > dt.datetime.utcnow(), "a slot already past would publish now"


def test_an_episode_keeps_the_slot_it_was_given(monkeypatch):
    """Re-running upload must not move a video to a later slot."""
    from pipeline.stages import upload

    monkeypatch.setenv("YOUTUBE_SCHEDULE", "1")
    monkeypatch.setenv("YOUTUBE_PRIVACY", "public")

    class Booked:
        publish_after = "2026-12-25T07:00:00+05:30"

    assert upload.release_at(Booked()) == "2026-12-25T01:30:00Z"


def test_two_episodes_never_share_a_slot():
    """Two videos at one time is two at once and then a silent day."""
    import datetime as dt

    from pipeline import schedule

    taken, seen = set(), []
    for _ in range(6):
        slot = schedule.free_slot(taken=taken)
        key = slot.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M")
        assert key not in taken
        taken.add(key)
        seen.append(key)
    assert len(set(seen)) == 6


def test_a_slot_already_claimed_is_skipped():
    import datetime as dt

    from pipeline import schedule
    from pipeline.config import CHANNEL_TZ

    first = schedule.free_slot(taken=set())
    key = first.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M")
    second = schedule.free_slot(taken={key})
    assert second > first
    from pipeline.config import PUBLISH_SLOTS
    assert (second.astimezone(CHANNEL_TZ).hour,
            second.astimezone(CHANNEL_TZ).minute) in PUBLISH_SLOTS


def test_claimed_slots_are_read_from_the_record(monkeypatch):
    """From storage, not a counter: a runner is destroyed after every
    run, so a count kept anywhere else is a second truth that drifts."""
    import json

    from pipeline import archive, schedule

    records = {
        "record/a/manifest.json": {
            "platform_posts": [{"platform": "youtube", "external_id": "v1",
                                "publish_at": "2026-12-02T17:00:00Z"}]},
        "record/b/manifest.json": {
            "platform_posts": [{"platform": "youtube", "external_id": "v2"}]},
    }
    monkeypatch.setattr(archive, "_list_objects",
                        lambda t: [(k, 1, "m") for k in records])
    monkeypatch.setattr(archive, "read_object",
                        lambda k, t=None: json.dumps(records[k]).encode())

    class Configured:
        configured = True

    taken = schedule.taken_slots(Configured())
    assert taken == {"2026-12-02T17:00"}, (
        "an episode with no release time must not claim one"
    )


def test_unreachable_storage_does_not_block_publishing(monkeypatch):
    """A slot clash is worse than a bucket outage, but not much worse:
    failing to publish because the record could not be read would turn
    a storage blip into a silent day."""
    from pipeline import archive, schedule

    monkeypatch.setattr(archive, "_list_objects",
                        lambda t: (_ for _ in ()).throw(RuntimeError("down")))

    class Configured:
        configured = True

    assert schedule.taken_slots(Configured()) == set()
