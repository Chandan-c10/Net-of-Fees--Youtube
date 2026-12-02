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


def _auth_tool():
    """The consent tool, imported by path -- tools/ is not a package."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "tools" / "youtube_auth.py"
    spec = importlib.util.spec_from_file_location("youtube_auth_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, path


def test_consent_asks_for_exactly_what_the_pipeline_will_use():
    """Two scope lists is one too many.

    The tool kept its own copy, which knew about YOUTUBE_PLAYLISTS and
    had never heard of YOUTUBE_ANALYTICS. So the documented fix -- set
    YOUTUBE_ANALYTICS=1, then re-authorise -- ran a flow that asked for
    the upload scope alone and saved a token that could not read
    analytics. Nothing raised; the grant just never happened, and the
    operator set the variable three times before it was found.
    """
    from pipeline.stages import upload

    module, path = _auth_tool()
    assert module.wanted_scopes is upload.wanted_scopes, (
        "the tool must use the pipeline's scope list, not its own"
    )
    source = path.read_text(encoding="utf-8")
    for own in ("UPLOAD_SCOPE =", "PLAYLIST_SCOPE =", "ANALYTICS_SCOPE ="):
        assert own not in source, f"the tool defines {own} again; it will drift"


def test_the_opt_in_reaches_the_consent_screen(monkeypatch):
    """The variable has to change what consent asks for, or it is decoration."""
    from pipeline.stages import upload

    module, _ = _auth_tool()
    monkeypatch.delenv("YOUTUBE_ANALYTICS", raising=False)
    assert upload.ANALYTICS_SCOPE not in module.wanted_scopes()

    monkeypatch.setenv("YOUTUBE_ANALYTICS", "1")
    assert upload.ANALYTICS_SCOPE in module.wanted_scopes(), (
        "YOUTUBE_ANALYTICS=1 must widen the consent request"
    )


def _fake_google(monkeypatch, granted):
    """Stand in for google-auth, which is installed only where the
    pipeline actually talks to YouTube. A test that imports google
    passes here and fails on the runner -- that has happened."""
    import sys
    import types as _t

    seen = {}

    class Credentials:
        def __init__(self, scopes):
            self.scopes = scopes
            self.expired = False
            self.refresh_token = "r"

        @classmethod
        def from_authorized_user_file(cls, path, scopes=None):
            seen["path"] = path
            seen["scopes"] = scopes
            return cls(granted)

    creds_mod = _t.ModuleType("google.oauth2.credentials")
    creds_mod.Credentials = Credentials
    oauth2 = _t.ModuleType("google.oauth2")
    oauth2.credentials = creds_mod
    req_mod = _t.ModuleType("google.auth.transport.requests")
    req_mod.Request = object
    transport = _t.ModuleType("google.auth.transport")
    transport.requests = req_mod
    auth = _t.ModuleType("google.auth")
    auth.transport = transport
    google = _t.ModuleType("google")
    google.oauth2 = oauth2
    google.auth = auth
    for name, mod in (("google", google), ("google.auth", auth),
                      ("google.auth.transport", transport),
                      ("google.auth.transport.requests", req_mod),
                      ("google.oauth2", oauth2),
                      ("google.oauth2.credentials", creds_mod)):
        monkeypatch.setitem(sys.modules, name, mod)
    return seen


def test_the_analytics_opt_in_cannot_stop_publishing(tmp_path, monkeypatch):
    """2026-12-01: a scheduled run died with "invalid_scope: Bad Request".

    The token carried the upload scope. The process asked to load it
    with the analytics scope as well, because the variable was set, and
    Google refused the REFRESH -- so wanting to read view counts broke
    the credential that uploads the video. Loading must use what the
    token was granted, never what this process wishes it had.
    """
    from pipeline import channels
    from pipeline.stages import upload

    seen = _fake_google(monkeypatch, [upload.UPLOAD_SCOPE])
    monkeypatch.setenv("YOUTUBE_ANALYTICS", "1")
    token = tmp_path / "youtube_token.json"
    token.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(channels, "youtube_token_path", lambda key: token)

    creds = upload._credentials("default")
    assert creds.scopes == [upload.UPLOAD_SCOPE]
    assert seen["scopes"] is None, (
        "the stored token was loaded with a wider scope list than it was "
        "granted; that is what made the refresh fail"
    )


def test_analytics_refuses_on_the_token_not_the_variable(tmp_path, monkeypatch):
    """The variable says what to ask for; only the token says what was
    granted. Checking the variable let a run sail through to a failure
    at Google whose message named nothing the operator could fix."""
    from pipeline import analytics as an
    from pipeline import channels
    from pipeline.stages import upload

    _fake_google(monkeypatch, [upload.UPLOAD_SCOPE])
    monkeypatch.setenv("YOUTUBE_ANALYTICS", "1")
    import importlib
    importlib.reload(upload)
    token = tmp_path / "youtube_token.json"
    token.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(channels, "youtube_token_path", lambda key: token)

    with pytest.raises(ConfigError, match="does not carry the analytics scope"):
        an._client()


# ---- the proposer that reported nothing every run ----------------------


def test_a_usable_suggestion_survives_an_unexpected_format():
    """It required "- " and all four fields, and dropped everything else
    without a word. On 2026-12-01 the candidates file read "(the writer
    returned nothing usable)" and there was no way to tell whether the
    model had failed or the regex had."""
    from pipeline.candidates import parse

    for line in (
        "- The Blue Jackal | Panchatantra | 82 | A jackal dyes himself king.",
        "* The Golden Goose | Jataka | 74 | Greed undoes a gift.",
        "1. The Ant and the Grasshopper | Aesop | 65 | Work before winter.",
        "The Clever Hare | Jataka | 70 | A hare outwits a lion.",
        "- The Mice and the Elephants | Panchatantra | Small friends repay.",
        "- The Crow and the Pitcher | Aesop | 60",
    ):
        rows = parse(line)
        assert len(rows) == 1, f"dropped a usable suggestion: {line!r}"
        assert rows[0]["title"]
        assert rows[0]["source"]
        assert 0 <= rows[0]["score"] <= 100


def test_a_missing_score_sorts_in_the_middle_rather_than_being_dropped():
    from pipeline.candidates import parse

    rows = parse("- The Mice and the Elephants | Panchatantra | they repay")
    assert rows[0]["score"] == 50


def test_prose_and_table_furniture_are_still_refused():
    from pipeline.candidates import parse

    for line in ("Here are five stories you might consider.",
                 "- Title | Collection | Score | Why",
                 "|---|---|---|---|",
                 "- Story | Source | Score"):
        assert parse(line) == [], f"accepted furniture: {line!r}"


def test_the_prompt_drops_the_trend_section_when_there_is_nothing_in_it():
    """A section reading "(no trend signals found)" asks the model to
    prefer stories touching something that is not there. This channel
    retells a fixed corpus; trends are a bonus, never the basis."""
    from pipeline.candidates import prompt_for

    bare = prompt_for("Panchatantra", [], [], set(), wanted=5)
    assert "CURRENTLY BEING DISCUSSED" not in bare
    assert "no trend signals found" not in bare
    assert "Panchatantra" in bare

    class Topic:
        label = "ancient shipwreck found"
        signals = [1, 2]

    withtopics = prompt_for("Panchatantra", [Topic()], [], set(), wanted=5)
    assert "CURRENTLY BEING DISCUSSED" in withtopics


def test_the_story_profiles_look_for_story_words():
    """The keywords were inherited from a finance-and-history channel --
    space, ocean, empire, shipwreck -- and matched nothing a fable is
    about, so every run reported zero topics."""
    import importlib

    for name in ("storyboard", "storyboard_shorts"):
        words = importlib.import_module(f"profiles.{name}").TREND_KEYWORDS
        assert "fable" in words and "moral" in words
        for stale in ("shipwreck", "fossil", "climate", "space"):
            assert stale not in words, f"{name} still looks for {stale!r}"


def test_a_story_already_made_is_never_proposed(monkeypatch, tmp_path):
    """The prompt says not to. The model did anyway.

    On 2026-12-02 its highest-scored suggestion was The Monkey and the
    Crocodile -- already published, 9 views, 28% watched. An instruction
    in a prompt is not a guarantee, so the list is enforced in code.
    """
    from pipeline import analytics as an
    from pipeline import candidates, queue
    from pipeline.stages import script_gen

    answer = (
        "- The Monkey and the Crocodile | Panchatantra | 86 | already made\n"
        "- The Fox and the Grapes | Aesop | 79 | sour grapes\n"
    )
    monkeypatch.setattr(script_gen, "write_with_any_model", lambda p: answer)
    monkeypatch.setattr(queue, "titles", lambda *a, **k: [])
    monkeypatch.setattr(
        an, "table",
        lambda *a, **k: [{"title":
                          "The Monkey and the Crocodile | Panchatantra"}])

    class Profile:
        STORY_SOURCE = "Panchatantra"

    out = candidates.propose(Profile(), wanted=5, write=False)
    titles = [r["title"] for r in out["candidates"]]
    assert "The Monkey and the Crocodile" not in titles, (
        "proposed a story that is already published"
    )
    assert "The Fox and the Grapes" in titles
