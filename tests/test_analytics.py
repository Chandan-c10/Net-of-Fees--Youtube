"""Reading back what happened after a video went out.

The pipeline could publish and then knew nothing. These hold the part
that was easy to get wrong: a video with no data yet must not look like
a video nobody watched, and a wider scope must not be taken quietly.
"""

from __future__ import annotations

import json

import pytest

from pipeline import analytics
from pipeline.errors import ConfigError, StageError


class _Reports:
    def __init__(self, response, fail=False):
        self._response, self._fail = response, fail
        self.asked = []

    def query(self, **kw):
        self.asked.append(kw)
        outer = self

        class Q:
            def execute(self):
                if outer._fail:
                    raise RuntimeError("403 insufficient permissions")
                return outer._response
        return Q()


class _Client:
    def __init__(self, response, fail=False):
        self._reports = _Reports(response, fail)

    def reports(self):
        return self._reports


MEASURED = {
    "columnHeaders": [{"name": n} for n in analytics.METRICS],
    "rows": [[1200, 20, 45, 61.5, 30, 4, 7, 3]],
}


def test_a_measured_video_returns_its_figures():
    got = analytics.for_video(_Client(MEASURED), "abc123")
    assert got["views"] == 1200
    assert got["averageViewPercentage"] == 61.5
    assert got["measured"] is True


def test_a_video_with_no_data_is_not_a_video_nobody_watched():
    """Zeros and "too new to report" are different facts.

    A row of zeros returned as if measured would quietly teach the
    learning loop that the newest videos are the worst.
    """
    got = analytics.for_video(_Client({"columnHeaders": [], "rows": []}), "x")
    assert got["views"] == 0
    assert got["measured"] is False


def test_a_refused_request_raises_rather_than_returning_zeros():
    with pytest.raises(StageError, match="abc123"):
        analytics.for_video(_Client({}, fail=True), "abc123")


def test_the_window_covers_the_whole_life_of_the_video():
    client = _Client(MEASURED)
    analytics.for_video(client, "abc123")
    asked = client.reports().asked[0]
    assert asked["ids"] == "channel==MINE"
    assert asked["filters"] == "video==abc123"
    assert asked["startDate"] == analytics.EARLIEST


def test_the_analytics_scope_is_not_taken_quietly(monkeypatch):
    """A wider scope is a thing the consent screen shows and a person
    chooses. Without the opt-in, this must refuse and say how."""
    monkeypatch.delenv("YOUTUBE_ANALYTICS", raising=False)
    import importlib

    from pipeline.stages import upload
    importlib.reload(upload)
    with pytest.raises(ConfigError, match="YOUTUBE_ANALYTICS"):
        analytics._client()


def test_the_opt_in_adds_only_a_read_only_scope(monkeypatch):
    from pipeline.stages import upload

    monkeypatch.setenv("YOUTUBE_ANALYTICS", "1")
    monkeypatch.delenv("YOUTUBE_PLAYLISTS", raising=False)
    scopes = upload.wanted_scopes()
    assert upload.ANALYTICS_SCOPE in scopes
    assert all("readonly" in s or s.endswith("upload") for s in scopes), (
        "the opt-in widened write access, not just reading"
    )


def test_published_episodes_skips_what_never_went_out(monkeypatch):
    from pipeline import archive

    records = {
        "record/a/manifest.json": {
            "title": "Posted", "scenes": [1, 2],
            "platform_posts": [{"platform": "youtube", "external_id": "v1",
                                "posted_at": "t"}],
            "stages": {"script": {"data": {"written_by": "groq"}}},
        },
        "record/b/manifest.json": {
            "title": "Never posted", "platform_posts": [],
        },
    }
    monkeypatch.setattr(archive, "_list_objects",
                        lambda t: [(k, 1, "m") for k in records])
    monkeypatch.setattr(archive, "read_object",
                        lambda k, t=None: json.dumps(records[k]).encode())
    rows = analytics.published_episodes(object())
    assert [r["id"] for r in rows] == ["a"]
    assert rows[0]["written_by"] == "groq"


def test_the_table_ranks_by_what_the_story_earned(monkeypatch):
    """Sorted by percentage watched, not views: views measure what the
    platform showed, percentage measures what the story held."""
    from pipeline import archive

    stored = {
        "record/a/analytics.json": {"title": "Low hold, many views",
                                    "metrics": {"views": 9000,
                                                "averageViewPercentage": 20}},
        "record/b/analytics.json": {"title": "High hold, few views",
                                    "metrics": {"views": 300,
                                                "averageViewPercentage": 78}},
    }
    monkeypatch.setattr(archive, "_list_objects",
                        lambda t: [(k, 1, "m") for k in stored])
    monkeypatch.setattr(archive, "read_object",
                        lambda k, t=None: json.dumps(stored[k]).encode())
    ranked = analytics.table(object())
    assert ranked[0]["title"] == "High hold, few views"


def test_figures_are_stored_where_nothing_expires():
    """Under record/, which expiry never touches -- a measurement is the
    only copy of something that cannot be re-derived later."""
    from pipeline import archive

    key = analytics.analytics_key("panch01")
    assert key.startswith("record/")
    assert archive.is_permanent(key)
