"""Staying a Short.

The output is 1080x1920. Since 15 October 2024 YouTube publishes a
vertical video over three minutes as an ordinary long-form video, not a
Short, so it never enters the Shorts feed -- and 82% of this channel's
views are on a phone.

Measured on 2026-12-02, after the analytics scope finally worked:

    best video    19 scenes, 208 words,  81s, 150% watched, most views
    worst video   27 scenes, 271 words, 105s,   8% watched
    2026-12-01    21 scenes, 497 words, 193s -- over the cliff by 13s

Nothing in the pipeline noticed the third one until the figures came
back. These tests are that noticing.
"""

from __future__ import annotations

import pytest

from pipeline.errors import StageError
from pipeline.manifest import Manifest, Scene


def _script(words_per_scene, scenes):
    return [Scene(index=i + 1, text=" ".join(["word"] * words_per_scene),
                  visual_spec={}, image_prompt="a lion", voice="chandan_en")
            for i in range(scenes)]


def test_the_shape_that_actually_worked_passes():
    """19 scenes of 11 words: the best-performing video on the channel."""
    from pipeline.stages.script_gen import _check_length, estimated_seconds

    script = _script(11, 19)
    assert 70 < estimated_seconds(script) < 90
    _check_length(script)


def test_the_script_that_missed_the_cliff_is_refused():
    """21 scenes of 24 words is what published on 2026-12-01."""
    from pipeline.stages.script_gen import _check_length

    with pytest.raises(StageError, match="three minutes"):
        _check_length(_script(24, 21))


def test_the_refusal_is_retryable_not_fatal():
    """StageError, not ValidationError.

    The script stage retries StageError with the message fed back to the
    model, so a long script costs a second request rather than the
    day's video. ValidationError would classify as needs_human and the
    slot would publish nothing.
    """
    from pipeline.errors import ValidationError
    from pipeline.stages.script_gen import _check_length

    try:
        _check_length(_script(24, 21))
    except StageError as exc:
        assert not isinstance(exc, ValidationError)
        assert "200 words" in str(exc), "the refusal must say what to do"


def test_a_script_drifting_long_is_warned_about_but_allowed():
    """Still a Short at 130s. Worth saying, not worth losing a slot."""
    from pipeline.stages.script_gen import _check_length

    said = []

    class Log:
        def warning(self, msg):
            said.append(msg)

    _check_length(_script(17, 20), log=Log())
    assert said and "81s" in said[0]


def test_an_empty_script_is_left_to_the_other_checks():
    from pipeline.stages.script_gen import _check_length

    _check_length([])


def test_the_measured_narration_is_the_backstop():
    """The estimate can be wrong; the audio cannot.

    Runs after narration and before any frame is rendered, so a story
    that reads longer than its word count predicted still cannot reach
    YouTube as a non-Short.
    """
    from pipeline.stages.voice import _refuse_if_too_long_to_be_a_short

    class Log:
        def debug(self, msg): pass
        def warning(self, msg): pass

    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="A Story")
    m.scenes = _script(11, 19)
    for s in m.scenes:
        s.duration_sec = 4.2                      # 19 * 4.2 = 80s
    _refuse_if_too_long_to_be_a_short(m, Log())

    for s in m.scenes:
        s.duration_sec = 10.2                     # 19 * 10.2 = 194s
    with pytest.raises(StageError, match="long-form"):
        _refuse_if_too_long_to_be_a_short(m, Log())


def test_the_ceiling_is_settable(monkeypatch):
    from pipeline.stages.voice import _refuse_if_too_long_to_be_a_short

    class Log:
        def debug(self, msg): pass

    m = Manifest.new("e2", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="A Story")
    m.scenes = _script(11, 19)
    for s in m.scenes:
        s.duration_sec = 5.0                      # 95s
    monkeypatch.setenv("SHORTS_CEILING_SEC", "60")
    with pytest.raises(StageError):
        _refuse_if_too_long_to_be_a_short(m, Log())


def test_the_contract_states_the_three_minute_rule():
    """A number the model has to respect belongs in its instructions,
    not only in a check that rejects it afterwards."""
    from pipeline.stages.script_gen import SHAPE_NUMBERS, WORDS_PER_SCENE
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "three minutes" in contract
    assert f"About {WORDS_PER_SCENE} words a scene" in contract
    assert (f"Between {SHAPE_NUMBERS['low']} and "
            f"{SHAPE_NUMBERS['high']} scenes") in contract


# ---- what the published guidance adds, and where it is overridden ----
#
# Short-form guidance says 15-30s, and 35-45s where there is something
# to explain. This channel's own best video is 81s. The default follows
# the channel, because one real measurement beats general advice, but
# the target is a setting so the short end can be tried on the figures
# rather than argued about.


def test_the_target_length_is_a_setting(monkeypatch):
    import importlib

    from pipeline.stages import script_gen

    monkeypatch.setenv("STORY_TARGET_SEC", "45")
    importlib.reload(script_gen)
    try:
        shape = script_gen.SHAPE_NUMBERS
        assert 40 <= shape["seconds"] <= 50
        assert 100 <= shape["words"] <= 130, "about 116 words at 45 seconds"
        assert 9 <= shape["low"] <= 11
        assert (f"Between {shape['low']} and {shape['high']} scenes"
                in script_gen.STORY_CONTRACT), (
            "the contract has to carry the new numbers, not just the code"
        )
    finally:
        monkeypatch.delenv("STORY_TARGET_SEC", raising=False)
        importlib.reload(script_gen)


def test_the_default_follows_the_channel_not_the_advice():
    from pipeline.stages.script_gen import SHAPE_NUMBERS

    assert SHAPE_NUMBERS["seconds"] == 85, (
        "the default is the channel's own best-performing length, not the "
        "15-30s the guidance suggests"
    )


def test_any_sane_target_still_stays_a_short(monkeypatch):
    """Whatever the target is set to, the shape it asks for must not
    produce a script the length check would then refuse."""
    import importlib

    from pipeline.stages import script_gen

    for seconds in (30, 45, 60, 85, 110, 150):
        monkeypatch.setenv("STORY_TARGET_SEC", str(seconds))
        importlib.reload(script_gen)
        shape = script_gen.SHAPE_NUMBERS
        longest = shape["high"] * script_gen.WORDS_PER_SCENE
        estimate = longest * script_gen.SECONDS_PER_WORD
        assert estimate < script_gen.SHORTS_CEILING_SEC, (
            f"target {seconds}s asks for up to {shape['high']} scenes, "
            f"about {estimate:.0f}s, which the length check would refuse"
        )
    monkeypatch.delenv("STORY_TARGET_SEC", raising=False)
    importlib.reload(script_gen)


def test_the_opening_must_start_mid_action():
    """50-60% of viewers leave inside three seconds, deciding while they
    hear the first sentence. The worst video on the channel opened "a
    tortoise lived beside a lake" and measured 8% watched."""
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "IN THE MIDDLE OF THE ACTION" in contract
    assert "three seconds" in contract


def test_the_ending_must_earn_a_rewatch():
    """The one video watched at 150% was played twice. A loopable
    ending is the documented mechanism, and nothing asked for one."""
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "worth a rewatch" in contract
    assert "150%" in contract
