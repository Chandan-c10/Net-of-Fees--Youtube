"""Script parsing: the contract between script_gen and every later stage."""

from __future__ import annotations

import pytest

from pipeline import script_format
from pipeline.errors import ValidationError
from pipeline.script_format import parse, render, to_scenes, validate_against_snapshot

GOOD = """# Title

[SCENE 1 | chart: breakeven]
Charges took 41 percent.

[SCENE 2 | chart: fee_stack | annotate: stt, gst]
Six line items, 62 rupees.
"""


def test_parses_scenes_and_attributes():
    scenes = to_scenes(parse(GOOD))
    assert [s.index for s in scenes] == [1, 2]
    assert scenes[1].visual_spec["data_key"] == "fee_stack"
    assert scenes[1].visual_spec["annotate"] == ["stt", "gst"]


def test_round_trip_is_lossless():
    scenes = to_scenes(parse(GOOD))
    again = to_scenes(parse(render(scenes, "Title")))
    assert [s.index for s in again] == [s.index for s in scenes]
    assert again[1].visual_spec == scenes[1].visual_spec


@pytest.mark.parametrize("bad,match", [
    ("[SCENE 1]\ntext\n[SCENE 3]\nmore", "no gaps"),
    ("[SCENE 1]\ntext\n[SCENE 1]\nmore", "duplicate"),
    ("no headers here", "no \\[SCENE"),
    ("[SCENE 1]\n", "no narration"),
    ("[SCENE 1 | bogus: x]\ntext", "unknown scene attribute"),
    ("[SCENE 2]\na\n[SCENE 1]\nb", "out of order"),
])
def test_malformed_scripts_are_rejected(bad, match):
    with pytest.raises(ValidationError, match=match):
        parse(bad)


def test_missing_data_key_returns_a_validation_error(fixture_snapshot):
    """The check that catches a scene the model invented."""
    import profiles
    scenes = to_scenes(parse("[SCENE 1 | chart: invented_key]\ntext here"))
    with pytest.raises(ValidationError, match="absent from"):
        validate_against_snapshot(scenes, fixture_snapshot,
                                  profiles.load("trading"))


def test_known_data_keys_pass(fixture_snapshot):
    import profiles
    scenes = to_scenes(parse(GOOD))
    validate_against_snapshot(scenes, fixture_snapshot, profiles.load("trading"))


def test_a_profiles_charts_are_valid_keys(fixture_snapshot):
    """A chart the profile implements needs no matching snapshot field."""
    import profiles
    scenes = to_scenes(parse("[SCENE 1 | chart: drag_ladder]\n41 percent gone."))
    validate_against_snapshot(scenes, fixture_snapshot, profiles.load("trading"))


# ---- the picture directive --------------------------------------------


def test_an_image_line_is_parsed_and_kept_out_of_the_narration():
    """The directive must never reach the voice engine.

    A line left in the body gets read aloud, and "IMAGE: a man in his
    fifties" in the middle of a story is unrecoverable.
    """
    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\n"
        "IMAGE: a man on a doorstep at dusk, head lowered; medium shot\n\n"
        "He had not told anyone about the debt.\n"))
    assert scenes[0].text == "He had not told anyone about the debt."
    assert "IMAGE" not in scenes[0].text
    assert scenes[0].image_prompt.startswith("a man on a doorstep")


def test_the_directive_is_case_insensitive():
    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nimage: eleven coins, close up\n\nEleven coins.\n"))
    assert scenes[0].image_prompt == "eleven coins, close up"


def test_the_word_image_inside_a_sentence_is_still_narration():
    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nThe image of him stayed with her.\n"))
    assert scenes[0].text == "The image of him stayed with her."
    assert scenes[0].image_prompt == ""


def test_two_image_lines_in_one_scene_are_refused():
    with pytest.raises(ValidationError, match="two IMAGE"):
        script_format.parse(
            "[SCENE 1]\n\nIMAGE: a doorstep\nIMAGE: a table\n\nA line.\n")


def test_a_scene_of_only_an_image_line_has_no_narration():
    """Stripping the directive must not turn a real error into silence."""
    with pytest.raises(ValidationError, match="no narration"):
        script_format.parse("[SCENE 1]\n\nIMAGE: a doorstep at dusk\n")


def test_a_picture_script_survives_a_round_trip():
    original = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nIMAGE: a doorstep at dusk; wide shot\n\nOne.\n\n"
        "[SCENE 2 | voice: chandan_en]\n\nIMAGE: coins, close up\n\nTwo.\n"))
    again = script_format.to_scenes(
        script_format.parse(script_format.render(original, "T")))
    assert [(s.text, s.image_prompt) for s in again] == \
           [(s.text, s.image_prompt) for s in original]


# ---- bringing your own script -----------------------------------------


def test_a_story_opening_needs_no_figure():
    """"The opening claim must carry a figure" is right for a profile
    whose whole claim is a number, and wrong for a story: "On the bank of
    a great river stood a rose-apple tree" is a perfectly good hook."""
    import profiles
    from pipeline.stages.script_gen import _check_hook

    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nIMAGE: a tree by a river\n\n"
        "On the bank of a great river stood a rose-apple tree.\n"))
    _check_hook(scenes, profiles.load("storyboard_shorts"))


def test_a_chart_profile_still_needs_its_figure():
    import pytest as _pytest

    import profiles
    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _check_hook

    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nCharges took most of a small win.\n"))
    with _pytest.raises(StageError, match="no number"):
        _check_hook(scenes, profiles.load("trading"))


def test_previewing_is_refused_whatever_the_subject():
    """"In this video we will" loses viewers on any subject."""
    import pytest as _pytest

    import profiles
    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _check_hook

    scenes = script_format.to_scenes(script_format.parse(
        "[SCENE 1]\n\nIn this video we will hear about a monkey.\n"))
    with _pytest.raises(StageError, match="preview"):
        _check_hook(scenes, profiles.load("storyboard_shorts"))


def test_the_file_engine_refuses_clearly_when_there_is_no_script(tmp_path):
    import pytest as _pytest

    from pipeline.errors import ConfigError
    from pipeline.manifest import Episode
    from pipeline.stages.script_gen import _from_file

    ep = Episode("777", tmp_path)
    ep.ensure_dirs()
    with _pytest.raises(ConfigError, match="no script at"):
        _from_file(ep)


def test_the_file_engine_reads_the_script_as_written(tmp_path):
    from pipeline.manifest import Episode
    from pipeline.stages.script_gen import _from_file

    ep = Episode("778", tmp_path)
    ep.ensure_dirs()
    ep.script.write_text("[SCENE 1]\n\nIMAGE: a tree\n\nA line.\n")
    assert "IMAGE: a tree" in _from_file(ep)


def test_a_committed_story_is_found_when_the_episode_has_none(
        tmp_path, monkeypatch):
    """`episodes/` is gitignored, correctly -- it fills with video. So a
    script written only there can never be seen by a machine that is
    not this one, which tied the whole pipeline to one laptop."""
    from pipeline.manifest import Episode
    from pipeline.stages import script_gen

    stories = tmp_path / "stories"
    stories.mkdir()
    (stories / "s1.md").write_text("[SCENE 1]\n\nIMAGE: a tree\n\nA line.\n")
    monkeypatch.setattr(script_gen, "STORIES_DIR", stories)

    ep = Episode("s1", tmp_path / "episodes")
    ep.ensure_dirs()
    assert "IMAGE: a tree" in script_gen._from_file(ep)


def test_the_episodes_own_script_wins_over_the_committed_one(
        tmp_path, monkeypatch):
    """Editing locally must not be silently overridden by what was
    pushed."""
    from pipeline.manifest import Episode
    from pipeline.stages import script_gen

    stories = tmp_path / "stories"
    stories.mkdir()
    (stories / "s2.md").write_text("[SCENE 1]\n\nthe committed one\n")
    monkeypatch.setattr(script_gen, "STORIES_DIR", stories)

    ep = Episode("s2", tmp_path / "episodes")
    ep.ensure_dirs()
    ep.script.write_text("[SCENE 1]\n\nthe local one\n")
    assert "the local one" in script_gen._from_file(ep)


def test_neither_place_having_a_script_names_both(tmp_path, monkeypatch):
    import pytest as _pytest

    from pipeline.errors import ConfigError
    from pipeline.manifest import Episode
    from pipeline.stages import script_gen

    monkeypatch.setattr(script_gen, "STORIES_DIR", tmp_path / "stories")
    ep = Episode("s3", tmp_path / "episodes")
    ep.ensure_dirs()
    with _pytest.raises(ConfigError, match="stories"):
        script_gen._from_file(ep)


# ---- the closing line on every video ----------------------------------


def _scene(index, text, image="a jackal beside a drum"):
    from pipeline.manifest import Scene

    return Scene(index=index, text=text, visual_spec={}, image_prompt=image,
                 voice="chandan_en")


def test_a_script_without_a_moral_ends_with_the_subscribe_line(monkeypatch):
    """With no moral to protect, last is the only place it can go."""
    from pipeline.stages.script_gen import add_outro, outro_line

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = [_scene(1, "The ducks lifted the stick."),
              _scene(2, "They flew without a word.")]
    assert add_outro(scenes) is True
    assert scenes[-1].text == outro_line()
    assert scenes[-1].index == 3


def test_the_closing_line_carries_the_last_picture(monkeypatch):
    """No extra drawing: the closing shot is the one the story ended on.

    A generator that is out of quota must not be asked for one more
    picture just to say "subscribe".
    """
    from pipeline.stages.script_gen import add_outro

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = [_scene(1, "The moral of the story.", image="a bear in a forest")]
    add_outro(scenes)
    assert scenes[-1].image_prompt == "a bear in a forest"


def test_running_the_script_stage_twice_adds_one_closing_line(monkeypatch):
    from pipeline.stages.script_gen import add_outro

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = [_scene(1, "Once upon a time.")]
    add_outro(scenes)
    add_outro(scenes)
    add_outro(scenes)
    assert len(scenes) == 2, "the subscribe line stacked up"


def test_the_closing_line_can_be_changed_or_turned_off(monkeypatch):
    from pipeline.stages.script_gen import add_outro

    monkeypatch.setenv("OUTRO_LINE", "Follow for a story every day.")
    scenes = [_scene(1, "Once upon a time.")]
    add_outro(scenes)
    assert scenes[-1].text == "Follow for a story every day."

    monkeypatch.setenv("OUTRO_LINE", "")
    bare = [_scene(1, "Once upon a time.")]
    assert add_outro(bare) is False
    assert len(bare) == 1


def test_nothing_is_appended_to_an_empty_script(monkeypatch):
    from pipeline.stages.script_gen import add_outro

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    assert add_outro([]) is False


# ---- a model that forgets the words -----------------------------------


SILENT = """# The Mice That Ate Iron

[SCENE 1 | voice: chandan_en]

IMAGE: a merchant at his door

Once upon a time, a merchant left his iron with a friend.

[SCENE 2 | voice: chandan_en]

IMAGE: a heap of rusting scales

[SCENE 3 | voice: chandan_en]

IMAGE: the merchant returning

The moral of the story. Trickery answers trickery.
"""


def test_a_scene_with_a_picture_and_no_words_is_dropped():
    """It costs a whole slot, because numbers must run 1..n with no gaps.

    A scene nobody speaks over has no duration: nothing is said, so
    nothing can be shown. Dropping it loses a picture, not a line.
    """
    from pipeline.script_format import drop_silent_scenes, parse

    fixed, dropped = drop_silent_scenes(SILENT)
    assert dropped == [2]
    scenes = parse(fixed)
    assert [s.index for s in scenes] == [1, 2], "the survivors were not renumbered"
    assert scenes[1].text.startswith("The moral")
    assert scenes[1].image == "the merchant returning"


def test_a_sound_script_is_returned_untouched():
    from pipeline.script_format import drop_silent_scenes

    good = SILENT.replace("IMAGE: a heap of rusting scales\n",
                          "IMAGE: a heap of rusting scales\n\nThe iron was gone.\n")
    fixed, dropped = drop_silent_scenes(good)
    assert dropped == []
    assert fixed == good, "a sound script must not be rewritten"


def test_the_scene_attributes_survive_renumbering():
    from pipeline.script_format import drop_silent_scenes, parse

    fixed, _ = drop_silent_scenes(SILENT)
    assert all(s.attrs.get("voice") == "chandan_en" for s in parse(fixed))


def test_a_hand_written_script_is_still_told_about_its_empty_scene():
    """`parse` stays strict: the repair is for generated scripts only."""
    import pytest

    from pipeline.errors import ValidationError
    from pipeline.script_format import parse

    with pytest.raises(ValidationError, match="no narration"):
        parse(SILENT)


# ---- a model having a bad moment is not a broken pipeline -------------


class _Profile:
    class visuals:
        @staticmethod
        def binds_data_keys():
            return False


GOOD_STORY = """# The Lion and the Woodcutter

[SCENE 1 | voice: chandan_en]

IMAGE: a woodcutter in a forest

Once upon a time, a woodcutter walked into the forest.

[SCENE 2 | voice: chandan_en]

IMAGE: a lion resting

The moral of the story. Kindness is repaid.
"""


def _stage(monkeypatch, answers, tmp_path, tries="3"):
    """Drive the script stage against a model that answers badly first."""
    import json

    from pipeline.manifest import Episode, Manifest
    from pipeline.stages import script_gen

    given = list(answers)
    seen_corrections = []

    def fake_story(m, profile, record=None, correction=""):
        seen_corrections.append(correction)
        if record is not None:
            record["written_by"] = "test"
        return given.pop(0)

    monkeypatch.setattr(script_gen, "_from_story", fake_story)
    monkeypatch.setenv("SCRIPT_TRIES", tries)
    ep = Episode("e1", tmp_path)
    ep.ensure_dirs()
    ep.snapshot.write_text(json.dumps({"title": "T", "kind": "story"}),
                           encoding="utf-8")
    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="The Lion and the Woodcutter")
    script_gen.run(ep, m, engine="story", profile=_Profile())
    return m, seen_corrections


def test_a_script_with_no_scene_headers_is_asked_for_again(tmp_path,
                                                           monkeypatch):
    """One of four slots lost in a week to a model's bad moment."""
    m, corrections = _stage(monkeypatch,
                            ["Here is your story, I hope you like it!", GOOD_STORY],
                            tmp_path)
    assert len(m.scenes) == 3, "the outro is scene 3"
    assert "rejected" in corrections[1], "the model was not told what was wrong"
    assert "SCENE" in corrections[1]


def test_a_scene_with_no_image_line_is_asked_for_again(tmp_path, monkeypatch):
    """Gate 1 catches this too, but only after the voice and pictures.

    Caught at writing time it costs one more request; caught at the
    gate it costs the slot.
    """
    no_picture = GOOD_STORY.replace("IMAGE: a lion resting\n\n", "")
    m, corrections = _stage(monkeypatch, [no_picture, GOOD_STORY], tmp_path)
    assert len(m.scenes) == 3
    assert "no IMAGE line" in corrections[1]


def test_a_good_script_is_not_asked_for_twice(tmp_path, monkeypatch):
    _m, corrections = _stage(monkeypatch, [GOOD_STORY], tmp_path)
    assert corrections == [""], "a sound script cost a second request"


def test_it_gives_up_after_the_last_try(tmp_path, monkeypatch):
    import pytest

    from pipeline.errors import ValidationError

    with pytest.raises(ValidationError):
        _stage(monkeypatch, ["nonsense", "still nonsense"], tmp_path,
               tries="2")


# ---- blocked stops it, harsh only asks ---------------------------------


GRIM = GOOD_STORY.replace("The moral of the story. Kindness is repaid.",
                          "He perished at once. The moral of the story. "
                          "Kindness is repaid.")
SWORN = GOOD_STORY.replace("Once upon a time, a woodcutter walked into "
                           "the forest.",
                           "Once upon a time, a bastard walked into the "
                           "forest.")


class _KidsProfile:
    HASHTAGS = ("#storiesforkids",)

    class visuals:
        @staticmethod
        def binds_data_keys():
            return False


def test_graphic_wording_is_asked_again_then_allowed(tmp_path, monkeypatch):
    """Animals are eaten in these collections. A channel that published
    nothing whenever a fable turned grim would publish very little."""
    import json

    from pipeline.manifest import Episode, Manifest
    from pipeline.stages import script_gen

    answers = [GRIM, GRIM]          # it never softens
    seen = []

    def fake_story(m, profile, record=None, correction=""):
        seen.append(correction)
        return answers.pop(0)

    monkeypatch.setattr(script_gen, "_from_story", fake_story)
    monkeypatch.setenv("SCRIPT_TRIES", "2")
    monkeypatch.delenv("CONTENT_FILTER", raising=False)
    ep = Episode("e1", tmp_path)
    ep.ensure_dirs()
    ep.snapshot.write_text(json.dumps({"title": "T"}), encoding="utf-8")
    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="The Lion and the Woodcutter")

    script_gen.run(ep, m, engine="story", profile=_KidsProfile())
    assert "graphic" in seen[1], "the writer was not asked to soften it"
    assert m.is_done("script"), "a grim fable cost the slot"


def test_blocked_language_stops_the_episode(tmp_path, monkeypatch):
    """Worth losing a slot over: this one costs advertising or an age
    restriction, not just tone."""
    import json

    import pytest

    from pipeline.errors import ValidationError
    from pipeline.manifest import Episode, Manifest
    from pipeline.stages import script_gen

    monkeypatch.setattr(script_gen, "_from_story",
                        lambda m, p, record=None, correction="": SWORN)
    monkeypatch.setenv("SCRIPT_TRIES", "2")
    monkeypatch.delenv("CONTENT_FILTER", raising=False)
    ep = Episode("e1", tmp_path)
    ep.ensure_dirs()
    ep.snapshot.write_text(json.dumps({"title": "T"}), encoding="utf-8")
    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="The Lion and the Woodcutter")

    with pytest.raises(ValidationError, match="advertising"):
        script_gen.run(ep, m, engine="story", profile=_KidsProfile())


# ---- the last words belong to the story -------------------------------


def _scenes(*texts):
    from pipeline.manifest import Scene

    return [Scene(index=i + 1, text=t, visual_spec={}, image_prompt="a lion",
                  voice="chandan_en") for i, t in enumerate(texts)]


def test_the_subscribe_line_comes_before_the_moral(monkeypatch):
    """A video that ends "subscribe for more" ends on an errand, and
    the lesson it spent ninety seconds earning is the second-to-last
    thing said instead of the last."""
    from pipeline.stages.script_gen import add_outro, outro_line

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = _scenes("A lion lived alone.", "He learned to share.",
                     "The moral of the story. Kindness is repaid.")
    assert add_outro(scenes, "chandan_en") is True
    assert scenes[-1].text.startswith("The moral"), "the moral must land last"
    assert scenes[-2].text == outro_line()


def test_scene_numbers_still_run_without_gaps(monkeypatch):
    """Inserting breaks 1..n, and the parser refuses gaps."""
    from pipeline.stages.script_gen import add_outro

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = _scenes("One.", "Two.", "The moral of the story. Be kind.")
    add_outro(scenes, "chandan_en")
    assert [s.index for s in scenes] == [1, 2, 3, 4]


def test_running_twice_still_adds_one(monkeypatch):
    from pipeline.stages.script_gen import add_outro

    monkeypatch.delenv("OUTRO_LINE", raising=False)
    scenes = _scenes("One.", "The moral of the story. Be kind.")
    add_outro(scenes, "chandan_en")
    add_outro(scenes, "chandan_en")
    assert len(scenes) == 3


# ---- the opening starts inside the story ------------------------------


def test_the_contract_asks_for_curiosity_not_a_formula():
    """The rule was "open on the strongest moment of curiosity" when it
    was written on 2026-12-01. It became "open in the middle of the
    action" the next day, once the figures showed where viewers leave:
    half of them inside three seconds, while the first sentence is
    still playing. Same intent, sharper instruction."""
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "IN THE MIDDLE OF THE ACTION" in contract
    assert "NEVER give away the moral" in contract
    assert 'Open with "Once upon a time"' not in contract, (
        "the mandated opening was dropped deliberately"
    )
    assert "Once upon a time" in contract, "but it is allowed, not banned"


def test_replacement_cliches_are_refused():
    """Dropping one formula installs a worse one unless forbidden."""
    import pytest

    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _check_hook

    for opening in ("In this story, you will discover a clever jackal.",
                    "What happened next will surprise you.",
                    "Let me tell you about a lion.",
                    "Have you ever wondered why crows gather?"):
        with pytest.raises(StageError, match="must state the finding"):
            _check_hook(_scenes(opening, "More."), _Profile)


def test_a_real_opening_passes():
    from pipeline.stages.script_gen import _check_hook

    _check_hook(_scenes(
        "The ducks had a plan to carry him away. It needed silence.",
        "More."), _Profile)
