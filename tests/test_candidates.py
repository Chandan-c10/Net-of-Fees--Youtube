"""Proposing stories, and refusing to queue them.

The boundary is the subject of most of these: a system that queued its
own suggestions would be the mass-produced output YouTube's
inauthentic-content policy names.
"""

from __future__ import annotations

import pytest

from pipeline import candidates

ANSWER = """Here are my suggestions:
- The Golden Goose | Jataka | 88 | Greed destroys the gift.
- The Banyan Deer | Jataka | 81 | A king learns mercy from a deer.
- The Blue Jackal | Panchatantra | 44 | Already made, lower value.
not a candidate line at all
- Malformed row without enough fields
"""


class _Topic:
    def __init__(self, label, signals=2):
        self.label = label
        self.signals = [None] * signals


def test_only_well_formed_rows_survive():
    rows = candidates.parse(ANSWER)
    assert [r["title"] for r in rows] == [
        "The Golden Goose", "The Banyan Deer", "The Blue Jackal"]


def test_candidates_come_back_best_first():
    assert [r["score"] for r in candidates.parse(ANSWER)] == [88, 81, 44]


def test_a_nonsense_score_is_clamped():
    rows = candidates.parse("- A Tale | Aesop | 400 | inflated\n")
    assert rows[0]["score"] == 100


def test_what_is_made_or_queued_is_not_proposed_again():
    avoid = candidates.already_known(["The Blue Jackal"],
                                     {"the golden goose"})
    assert "the blue jackal" in avoid
    assert "the golden goose" in avoid


def test_the_prompt_carries_the_evidence_and_the_measurements():
    """Both are the reason to trust a score at all."""
    performance = [
        {"title": "The Thirsty Crow", "scenes": 14,
         "metrics": {"measured": True, "averageViewPercentage": 72}},
        {"title": "The Blue Jackal", "scenes": 15,
         "metrics": {"measured": True, "averageViewPercentage": 60}},
        {"title": "The Three Fish", "scenes": 16,
         "metrics": {"measured": True, "averageViewPercentage": 41}},
    ]
    text = candidates.prompt_for("Panchatantra", [_Topic("ancient maps")],
                                 performance, {"the blue jackal"})
    assert "ancient maps" in text
    assert "The Thirsty Crow" in text and "72% watched" in text
    assert "the blue jackal" in text, "a made story was not excluded"
    assert "public domain" in text


def test_too_few_measurements_is_said_rather_than_guessed():
    text = candidates.prompt_for("Panchatantra", [], [], set())
    assert "not enough measured videos yet" in text


def test_the_file_tells_the_reader_nothing_is_queued():
    page = candidates.render(candidates.parse(ANSWER), [_Topic("ruins")])
    assert "Nothing here is queued" in page
    assert "stories/QUEUE.md" in page
    assert "The Golden Goose" in page
    assert "ruins" in page


def test_proposing_never_touches_the_queue(monkeypatch, tmp_path):
    """The one thing this must not do."""
    from pipeline import analytics, queue, trends
    from pipeline.stages import script_gen

    queue_file = tmp_path / "QUEUE.md"
    queue_file.write_text("- The Three Fish\n", encoding="utf-8")
    monkeypatch.setattr(queue, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(candidates, "CANDIDATES_FILE",
                        tmp_path / "CANDIDATES.md")
    monkeypatch.setattr(trends, "research", lambda *a, **k: {"topics": []})
    monkeypatch.setattr(trends, "default_sources", lambda p=None: [])
    monkeypatch.setattr(trends, "keywords_for", lambda p: ())
    monkeypatch.setattr(analytics, "table", lambda *a, **k: [])
    monkeypatch.setattr(script_gen, "write_with_any_model", lambda p: ANSWER)

    before = queue_file.read_text(encoding="utf-8")
    result = candidates.propose(object(), write=True)

    assert queue_file.read_text(encoding="utf-8") == before, \
        "the proposer wrote into the queue"
    assert len(result["candidates"]) == 3
    assert (tmp_path / "CANDIDATES.md").exists()


def test_a_dead_trend_source_does_not_stop_the_proposal(monkeypatch,
                                                        tmp_path):
    from pipeline import analytics, queue, trends
    from pipeline.stages import script_gen

    monkeypatch.setattr(queue, "QUEUE_FILE", tmp_path / "QUEUE.md")
    monkeypatch.setattr(candidates, "CANDIDATES_FILE", tmp_path / "C.md")
    monkeypatch.setattr(trends, "default_sources", lambda p=None: [])
    monkeypatch.setattr(trends, "keywords_for", lambda p: ())
    monkeypatch.setattr(trends, "research", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(analytics, "table", lambda *a, **k: [])
    monkeypatch.setattr(script_gen, "write_with_any_model", lambda p: ANSWER)

    assert len(candidates.propose(object())["candidates"]) == 3


def test_no_model_configured_says_which_key_would_do(monkeypatch):
    from pipeline.errors import ConfigError
    from pipeline.stages.script_gen import write_with_any_model

    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OLLAMA_HOST"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        write_with_any_model("anything")


# ---- naming a niche, or saying you cannot ------------------------------


def _measured(n, best=80, step=4, scenes=14):
    return [{"title": f"Story {i}", "scenes": scenes,
             "metrics": {"measured": True,
                         "averageViewPercentage": best - i * step}}
            for i in range(n)]


def test_too_few_videos_is_said_rather_than_ranked():
    """Three videos ranked is not a niche. The playbook this came from
    awards points for "audience interest evidence"; with no evidence
    that is a number invented to look like one."""
    report = candidates.niche_report(_measured(4), [])
    assert "too few to name a niche" in report
    assert "fortnight" in report


def test_a_real_sample_names_what_holds_attention():
    report = candidates.niche_report(_measured(12), [])
    assert "12 videos measured" in report
    assert "Holding attention:" in report and "Losing people:" in report
    assert "point spread" in report


def test_a_narrow_spread_is_called_noise():
    """Ten videos within a point of each other say nothing about
    subject, and a report that implied otherwise would be worse than
    silence."""
    report = candidates.niche_report(_measured(12, best=60, step=0.2), [])
    assert "probably noise" in report


def test_a_wide_spread_is_not_called_noise():
    assert "probably noise" not in candidates.niche_report(
        _measured(12, best=90, step=5), [])


def test_unmeasured_videos_do_not_count_towards_the_sample():
    rows = _measured(4) + [{"title": "New", "metrics": {"measured": False}}
                           for _ in range(10)]
    assert "too few" in candidates.niche_report(rows, [])
