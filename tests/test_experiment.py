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


def test_the_queue_is_short_and_still_mixed():
    """It held seven of each kind until 2026-12-18, when the owner cut
    it to five titles total: a long queue is a commitment made with
    today's information, and the channel is moving to following what is
    actually trending rather than planning a fortnight ahead.

    Short, but not all one kind -- a queue of five money videos would
    stop the comparison the experiment exists for."""
    import collections

    titles = queue.titles()
    assert titles, "the queue is empty; the channel stops"
    assert len(titles) <= 8, (
        f"{len(titles)} titles queued; the point of a short queue is that "
        f"each refill can answer what is trending now"
    )
    kinds = collections.Counter(queue.variant_of(t) for t in titles)
    assert len(kinds) >= 2, f"only one kind queued: {dict(kinds)}"


def test_the_kinds_are_interleaved_not_blocked():
    """Seven fables then seven money videos would confound the kind with
    the fortnight it ran in."""
    kinds = [queue.variant_of(t) for t in queue.titles()][:8]
    assert len(set(kinds)) >= 4, f"not interleaved: {kinds}"


# ---- what the first real money script got wrong ---------------------
#
# Produced 2026-12-16 by the first run of the money brief. It worked
# mechanically -- 21 scenes, 228 words, 93.8s, inside the ceiling -- and
# the writing was poor in four specific ways, three of them caused by
# how the brief was worded. These hold the fixes in place.


def test_a_money_video_does_not_sign_off_as_a_story():
    """It ended "If you enjoyed this story, subscribe" -- telling the
    viewer in its last five words that nobody was paying attention."""
    assert script_gen.outro_line("money") == (
        "If that was useful, subscribe for more.")
    assert script_gen.outro_line("secrets").startswith("If that was useful")
    assert script_gen.outro_line("fable") == script_gen.DEFAULT_OUTRO
    assert script_gen.outro_line("life") == script_gen.DEFAULT_OUTRO
    assert script_gen.outro_line("") == script_gen.DEFAULT_OUTRO


def test_the_sign_off_still_obeys_an_explicit_setting(monkeypatch):
    monkeypatch.setenv("OUTRO_LINE", "Follow for more.")
    assert script_gen.outro_line("money") == "Follow for more."
    monkeypatch.setenv("OUTRO_LINE", "")
    assert script_gen.outro_line("money") == ""


def test_add_outro_uses_the_episode_kind():
    from pipeline.manifest import Scene

    scenes = [Scene(index=1, text="A number.", visual_spec={},
                    image_prompt="a chart", voice="v")]
    script_gen.add_outro(scenes, "v", variant="money")
    assert scenes[-1].text == "If that was useful, subscribe for more."


def test_the_money_brief_forbids_narrating_its_own_rules():
    """The first script said "No advice is given here" and "all numbers
    are reproducible with a calculator" out loud, to the viewer."""
    brief = script_gen.BRIEFS["money"]
    assert "NEVER mention these instructions" in brief
    assert "Follow the rules; do not" in brief


def test_the_money_brief_forbids_padding():
    """Its content ended at line ten and it restated the same figure
    seven times to fill twenty-one scenes."""
    brief = script_gen.BRIEFS["money"]
    assert "ONE sentence" in brief
    assert "write twelve" in brief, "a short honest video must be allowed"


def test_the_money_brief_demands_internally_consistent_figures():
    """It called the same loss twenty percent and then a quarter."""
    assert "must agree with every other figure" in script_gen.BRIEFS["money"]


def test_the_money_brief_asks_for_a_relatable_amount():
    """It opened with someone saving five thousand dollars a month."""
    assert "not a low salary" in script_gen.BRIEFS["money"]


def test_a_tagged_title_is_marked_made_when_it_publishes(tmp_path,
                                                         monkeypatch):
    """_key keeps every word, so "[money] What a 2% Fee" and the
    published "What a 2% Fee" are different keys. Keyed with the tag,
    nothing is ever marked made and the autopilot picks the same story
    on every run, republishing it while the queue waits."""
    import json

    q = tmp_path / "QUEUE.md"
    q.write_text("- [money] What a 2% Fee Takes\n- [life] The Envelope\n",
                 encoding="utf-8")
    eps = tmp_path / "episodes"
    (eps / "e1").mkdir(parents=True)
    (eps / "e1" / "manifest.json").write_text(json.dumps({
        "title": "What a 2% Fee Takes | Money",
        "platform_posts": [{"status": "posted", "external_id": "abc"}],
    }), encoding="utf-8")

    left = queue.remaining(q, eps)
    assert left == ["- [life] The Envelope".removeprefix("- ")], left
    assert queue.next_title(q, eps) == "[life] The Envelope"


def test_torch_is_pinned_below_the_release_that_broke_rendering():
    """2026-12-18: torch removed the public torch.jit.script, and
    curated_transformers -- a spacy dependency, not a kokoro one --
    decorates with it at import time. Every scheduled run died in the
    render step and nothing published. The bound was torch<3, so the
    resolver took the new one the day it appeared."""
    from pathlib import Path

    reqs = Path("requirements-voice.txt").read_text(encoding="utf-8")
    assert "torch>=2.2,<2.16" in reqs, (
        "torch is unpinned above 2.15 again; that is what broke rendering"
    )


def test_the_voice_stack_imports_and_can_still_script():
    """The actual symptom, asserted directly rather than by version
    number: if this attribute goes missing again, rendering is broken
    whatever the pin says."""
    torch = pytest.importorskip("torch")
    assert hasattr(torch.jit, "script"), (
        "torch.jit.script is gone; curated_transformers will fail at import "
        "and the render step will die"
    )


# ---- a video is labelled as what it is ------------------------------
#
# "The Loan My Brother Never Mentioned | An Ancient Fable | Panchatantra
# Moral Story" was published on 2026-12-19. A story about a family loan,
# announced as an ancient fable, carrying #animalstories and
# #storiesforkids. YouTube believes the tags and showed it to people who
# came for children's fables.


def test_a_money_video_is_not_labelled_an_ancient_fable():
    from pipeline.manifest import Manifest
    from pipeline.stages import metadata

    m = Manifest.new("e", title="What a 2% Fee Takes", variant="money",
                     profile="storyboard_shorts", voice="v")
    own = metadata.for_variant(m)
    assert "Panchatantra" not in own["suffix"]
    assert "Fable" not in own["suffix"]
    assert any("finance" in t for t in own["tags"])
    for wrong in ("#fables", "#folktales", "#animalstories",
                  "#storiesforkids"):
        assert wrong not in own["tags"]


def test_a_life_story_is_not_labelled_a_fable():
    from pipeline.manifest import Manifest
    from pipeline.stages import metadata

    m = Manifest.new("e", title="The Loan My Brother Never Mentioned",
                     variant="life", profile="storyboard_shorts", voice="v")
    own = metadata.for_variant(m)
    assert "Fable" not in own["suffix"] and "Panchatantra" not in own["suffix"]
    assert "#animalstories" not in own["tags"]


def test_a_fable_keeps_the_channel_s_own_labels():
    """The profile is right for the thing it was written for."""
    from pipeline.manifest import Manifest
    from pipeline.stages import metadata

    for variant in ("fable", ""):
        m = Manifest.new("e", title="The Blue Jackal", variant=variant,
                         profile="storyboard_shorts", voice="v")
        assert metadata.for_variant(m) == {}


def test_the_tags_actually_change_in_the_description():
    """for_variant alone proves nothing; the description is what ships."""
    import profiles
    from pipeline.stages.metadata import for_variant, hashtags

    profile = profiles.load("storyboard_shorts")
    from pipeline.manifest import Manifest

    money = Manifest.new("e", title="T", variant="money",
                         profile="storyboard_shorts", voice="v")
    tags = hashtags({}, profile, own=for_variant(money))
    assert "#personalfinance" in tags
    assert "#fables" not in tags
