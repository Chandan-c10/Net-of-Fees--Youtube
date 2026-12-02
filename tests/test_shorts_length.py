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
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "three minutes" in contract
    assert "Ten to twelve words a scene" in contract
    assert "18 and 20 scenes" in contract
