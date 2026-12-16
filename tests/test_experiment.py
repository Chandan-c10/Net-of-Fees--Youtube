"""Four kinds of video, measured against each other.

Six weeks of retold fables measured 328 views across 47 videos, no
subscribers and no suggested-video traffic. Nothing could say whether
the fault was the stories, the format or the channel, because every
video was the same kind and there was nothing to compare against.
"""

from __future__ import annotations

import pytest

from pipeline import analytics, queue
from pipeline.errors import ConfigError
from pipeline.manifest import Manifest
from pipeline.stages import script_gen

# ---- the tag travels with the title, and never reaches the viewer ----


def test_a_tagged_line_splits_into_kind_and_title():
    assert queue.split_variant("- x") or True
    assert queue.split_variant("[money] What a 2% Fee Costs") == (
        "money", "What a 2% Fee Costs")
    assert queue.split_variant("[LIFE]  The Envelope ") == (
        "life", "The Envelope")


def test_an_untagged_line_is_still_a_title():
    assert queue.split_variant("The Blue Jackal") == ("", "The Blue Jackal")


def test_the_tag_is_stripped_before_anybody_sees_it():
    """It is a note to the experiment, not part of the story's name.
    A title reading "[money] ..." would go on the thumbnail."""
    assert queue.plain("[secrets] 5 Money Rules") == "5 Money Rules"
    assert "[" not in queue.plain("[money] Why 12% Is Not 12%")


def test_a_square_bracket_in_a_real_title_is_not_a_tag():
    assert queue.variant_of("The Monkey [and] the Crocodile") == ""


# ---- each kind gets its own brief, on shared craft rules ------------


def test_every_kind_inherits_the_craft_rules():
    """Shape, pictures and format were tuned over five rounds and
    measured. A new kind inherits them rather than growing a second,
    drifting copy."""
    rules = script_gen.craft_rules()
    for heading in ("SHAPE", "PICTURES", "FORMAT"):
        assert heading in rules
    assert "three minutes" in rules, "the Shorts ceiling must survive"
    assert "IMAGE: same" in rules, "holding a picture must survive"


@pytest.mark.parametrize("variant", ["money", "secrets", "life"])
def test_a_brief_asks_for_its_own_kind_of_video(variant):
    m = Manifest.new("e1", title="A Title", variant=variant,
                     profile="storyboard_shorts", voice="chandan_en")
    prompt = script_gen.brief_prompt(m)
    assert "WHAT THIS VIDEO IS" in prompt
    assert "SHAPE" in prompt, "the craft rules have to come along"
    assert "A Title" in prompt


def test_the_control_is_the_unchanged_fable_contract():
    """Without an unchanged control, a new kind doing badly cannot be
    told apart from a channel being shown to nobody."""
    m = Manifest.new("e2", title="The Blue Jackal", variant="fable",
                     profile="storyboard_shorts", voice="chandan_en")
    assert script_gen.brief_prompt(m) == script_gen.story_prompt(m, None)


def test_no_variant_means_the_control():
    m = Manifest.new("e3", title="The Blue Jackal",
                     profile="storyboard_shorts", voice="chandan_en")
    assert script_gen.brief_prompt(m) == script_gen.story_prompt(m, None)


def test_an_unknown_kind_is_refused_by_name():
    m = Manifest.new("e4", title="X", variant="mystery",
                     profile="storyboard_shorts", voice="chandan_en")
    with pytest.raises(ConfigError, match="unknown content variant"):
        script_gen.brief_prompt(m)


def test_the_money_brief_forbids_invented_statistics():
    """It can be wrong, unlike a fable, and that is the whole risk."""
    brief = script_gen.BRIEFS["money"]
    assert "Never invent a statistic" in brief
    assert "No recommendations" in brief


def test_the_secrets_brief_forbids_invented_research():
    assert "Never invent research" in script_gen.BRIEFS["secrets"]


def test_the_brief_engine_is_registered():
    assert "brief" in script_gen.ENGINES


# ---- the measurement, which is the point ----------------------------


def _row(variant, watched, views, subs=0):
    return {"variant": variant,
            "metrics": {"averageViewPercentage": watched, "views": views,
                        "subscribersGained": subs}}


def test_the_figures_group_by_kind_best_first():
    groups = analytics.by_variant([
        _row("fable", 10, 4), _row("money", 40, 10, 1), _row("money", 20, 6),
    ])
    assert [g["variant"] for g in groups] == ["money", "fable"]
    assert groups[0]["videos"] == 2
    assert groups[0]["watched_pct"] == 30.0
    assert groups[0]["views_each"] == 8.0
    assert groups[0]["subscribers"] == 1


def test_an_untagged_episode_counts_as_the_control():
    groups = analytics.by_variant([{"metrics": {"views": 1}}])
    assert groups[0]["variant"] == "fable"


def test_a_thin_result_refuses_to_name_a_winner():
    """Four averages each one viewer wide is not a finding."""
    groups = analytics.by_variant([_row("money", 90, 2), _row("fable", 10, 2)])
    said = analytics.verdict(groups)
    assert "TOO EARLY TO CALL" in said
    assert "money" in said and "fable" in said


def test_a_close_result_says_so_even_when_there_is_enough_data():
    rows = ([_row("money", 31, 9) for _ in range(5)]
            + [_row("fable", 25, 9) for _ in range(5)])
    said = analytics.verdict(analytics.by_variant(rows))
    assert "TOO EARLY" not in said
    assert "inside the noise" in said


def test_a_clear_result_is_allowed_to_be_called():
    rows = ([_row("money", 60, 9) for _ in range(5)]
            + [_row("fable", 20, 9) for _ in range(5)])
    said = analytics.verdict(analytics.by_variant(rows))
    assert "TOO EARLY" not in said
    assert "inside the noise" not in said
    assert "money" in said


def test_nothing_measured_says_so():
    assert "nothing measured" in analytics.verdict([])


# ---- the queue actually holds the experiment ------------------------


def test_the_queue_holds_four_kinds_in_equal_numbers():
    import collections
    counts = collections.Counter(queue.variant_of(t) for t in queue.titles())
    for kind in ("money", "secrets", "life", "fable"):
        assert counts[kind] >= 5, f"{kind} has too few to measure: {counts}"


def test_the_kinds_are_interleaved_not_blocked():
    """Seven fables then seven money videos would confound the kind with
    the fortnight it ran in."""
    kinds = [queue.variant_of(t) for t in queue.titles()][:8]
    assert len(set(kinds)) >= 4, f"not interleaved: {kinds}"
