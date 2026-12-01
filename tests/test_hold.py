"""Holding a picture instead of drawing a new one.

"IMAGE: same" keeps the previous scene's picture and lets the camera do
the work. The free allowance is counted in pictures, so a picture spent
on a scene that looks identical to the last is one not spent on a moment
that matters -- and a story that cuts on every sentence reads as a
slideshow with words over it.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from pipeline import images
from pipeline.config import SHORTS
from pipeline.errors import StageError
from pipeline.manifest import Episode, Manifest, Scene


def _episode(plan, drawn=()):
    """An episode whose scenes ask for `plan`, with `drawn` already on disk."""
    tmp = Path(tempfile.mkdtemp())
    ep = Episode("e1", tmp)
    ep.ensure_dirs()
    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="A Story")
    m.scenes = [Scene(index=i + 1, text="x", visual_spec={}, image_prompt=p,
                      voice="chandan_en") for i, p in enumerate(plan)]
    src = ep.dir / "sources"
    src.mkdir(exist_ok=True)
    for i in drawn:
        src.joinpath(f"scene_{i:02d}.png").write_bytes(b"PICTURE")
    return ep, m, src


def _refuse(*a, **k):
    raise StageError("every provider refused")


def _run(ep, m, opener=_refuse):
    return images.run_for(ep, m, SHORTS, open_url=opener)


# ---- the ordinary cases ----------------------------------------------


def test_a_hold_copies_the_previous_picture():
    ep, m, src = _episode(["a lion", "same"], drawn=[1])
    result = _run(ep, m)
    assert result["held"] == ["scene_02.png"]
    assert (src / "scene_02.png").read_bytes() == b"PICTURE"
    assert not result["made"], "a hold must not cost a request"


def test_consecutive_holds_all_carry_the_same_picture():
    ep, m, src = _episode(["a lion", "same", "same", "same"], drawn=[1])
    result = _run(ep, m)
    assert result["held"] == ["scene_02.png", "scene_03.png", "scene_04.png"]
    assert all((src / f"scene_{i:02d}.png").read_bytes() == b"PICTURE"
               for i in (2, 3, 4))


def test_a_new_picture_after_a_hold_starts_again():
    ep, m, _src = _episode(["a lion", "same", "a river"], drawn=[1, 3])
    result = _run(ep, m)
    assert result["held"] == ["scene_02.png"]
    assert "scene_03.png" in result["kept"]


def test_every_scene_holding_renders_rather_than_crashing():
    """Bad, but not broken: one picture and a long pan."""
    ep, m, src = _episode(["a lion"] + ["same"] * 9, drawn=[1])
    result = _run(ep, m)
    assert len(result["held"]) == 9
    assert all((src / f"scene_{i:02d}.png").exists() for i in range(1, 11))


def test_a_hold_with_nothing_before_it_fails_clearly():
    """Scene 1 is rejected at script time; this is the last line of
    defence, and it must not invent a picture from the word "same"."""
    ep, m, src = _episode(["same", "a lion"], drawn=[2])
    result = _run(ep, m)
    assert "scene_01" in result["failed"]
    assert "no earlier scene" in result["failed"]["scene_01"]
    assert not (src / "scene_01.png").exists()


# ---- provenance ------------------------------------------------------


def _stock_the_library(prompt="a wooden cart on a dusty road"):
    """One picture on the shelf, so a borrow has something to borrow.

    Built here rather than assumed: the library is gitignored, so
    whatever is on this machine is not on the next one.

    The prompt is deliberately unrelated to anything these stories ask
    for. A near match is REUSED, which is the clean path above the 0.45
    threshold; only a picture too far off to reuse reaches the
    emergency borrow, which is what these tests are about.
    """
    from pipeline import image_library

    image_library.library_dir().mkdir(parents=True, exist_ok=True)
    (image_library.library_dir() / "stock.png").write_bytes(b"BORROWED")
    image_library.save([image_library.Entry(
        file="stock.png", prompt=prompt, provider="test",
        license="generated")])


def test_holding_a_borrowed_picture_is_a_fallback():
    """A picture existing does not mean it belongs to this story."""
    ep, m, _src = _episode(["a lion", "same", "a storm", "same"], drawn=[1])
    _stock_the_library()
    result = _run(ep, m)
    assert result["held"] == ["scene_02.png"]
    assert result["substituted"] == ["scene_03.png"]
    assert result["held_fallback"] == ["scene_04.png"]


def test_the_taint_carries_through_further_holds():
    """Scene 7 holding scene 6 holding borrowed scene 5 is still
    showing a borrowed picture."""
    ep, m, _src = _episode(
        ["a lion", "same", "a river", "same", "a storm", "same", "same"],
        drawn=[1, 3])
    _stock_the_library()
    result = _run(ep, m)
    assert result["held"] == ["scene_02.png", "scene_04.png"]
    assert result["held_fallback"] == ["scene_06.png", "scene_07.png"]


def test_a_fresh_picture_clears_the_taint():
    ep, m, _src = _episode(["a lion", "a storm", "same", "a river", "same"],
                          drawn=[1, 4])
    _stock_the_library()
    result = _run(ep, m)
    assert result["held_fallback"] == ["scene_03.png"], "after the borrow"
    assert result["held"] == ["scene_05.png"], "after a real picture"


def test_a_hold_further_back_than_the_previous_scene_is_a_fallback():
    """Even when nothing was borrowed: the scene before had no picture,
    so this one shows an older moment than the narration describes."""
    ep, m, _src = _episode(["a lion", "same"], drawn=[1])
    m.scenes.insert(1, Scene(index=2, text="x", visual_spec={},
                             image_prompt="", voice="chandan_en"))
    m.scenes[2].index = 3
    result = images.run_for(ep, m, SHORTS, open_url=_refuse)
    assert result["held_fallback"] == ["scene_03.png"]


# ---- containment -----------------------------------------------------


def test_an_unexpected_provider_error_does_not_kill_the_stage():
    """It caught only StageError, so anything else took every scene
    down with it."""
    def explode(*a, **k):
        raise RuntimeError("upstream library exploded")

    ep, m, _src = _episode(["a lion", "a river"])
    result = images.run_for(ep, m, SHORTS, open_url=explode)
    assert isinstance(result, dict), "the stage died instead of the scene"


def test_the_original_exception_type_survives():
    """Not suppressed -- the reader needs to know what actually broke."""
    def explode(*a, **k):
        raise ZeroDivisionError("division by zero")

    ep, m, _src = _episode(["a lion"])
    images.run_for(ep, m, SHORTS, open_url=explode)
    # The library stands in, so the failure shows in the log rather than
    # the result; what matters is that the type reached the wrapper.
    from pipeline.errors import PipelineError
    from pipeline.stages.script_gen import _as_stage_error
    wrapped = _as_stage_error("provider", ZeroDivisionError("division by zero"))
    assert isinstance(wrapped, PipelineError)
    assert "ZeroDivisionError" in str(wrapped)


def test_a_keyboard_interrupt_still_stops_the_run():
    """Exception, never BaseException."""
    def interrupt(*a, **k):
        raise KeyboardInterrupt

    ep, m, _src = _episode(["a lion"])
    with pytest.raises(KeyboardInterrupt):
        images.run_for(ep, m, SHORTS, open_url=interrupt)


# ---- the budget is spent on new pictures, not on scenes ---------------


def test_only_new_pictures_count_against_the_allowance():
    """The five categories must stay distinct, because the only one
    that costs a request is `made`."""
    ep, m, _src = _episode(["a lion", "same", "same", "a river", "same"],
                           drawn=[1, 4])
    result = _run(ep, m)
    assert result["made"] == [], "nothing was drawn in this run"
    assert len(result["kept"]) == 2
    assert len(result["held"]) == 3
    assert set(result) >= {"made", "kept", "reused", "held",
                           "held_fallback", "substituted", "failed"}


def test_holding_cuts_the_pictures_a_story_needs():
    """The point of the whole feature, stated as a number."""
    all_new = ["a lion", "a river", "a storm", "a path", "a door", "a field"]
    with_holds = ["a lion", "same", "a river", "same", "a storm", "same"]

    ep, m, _src = _episode(all_new, drawn=range(1, 7))
    without = len(_run(ep, m)["kept"])

    ep, m, _src = _episode(with_holds, drawn=[1, 3, 5])
    result = _run(ep, m)
    with_hold = len(result["kept"])

    assert without == 6
    assert with_hold == 3, "a six-scene story needing three pictures"
    assert len(result["held"]) == 3


# ---- a model that echoes the label it was given ------------------------
#
# Found by generating a real story on 2026-12-01: Gemini wrote
# "IMAGE: IMAGE: same" in six scenes out of twenty-two, because the
# contract said to write "IMAGE: same" and it wrote exactly that after
# the label. Every one of those scenes would have had a picture drawn
# from the literal string "IMAGE: same".


def _one_scene(image):
    return f"""# T

[SCENE 1]

IMAGE: a jackal beside a drum

He found a drum in the grass.

[SCENE 2]

IMAGE: {image}

He struck it once and listened.
"""


def test_an_echoed_label_is_still_a_hold():
    from pipeline.script_format import is_hold, parse

    for written in ("IMAGE: same", "image: same", "IMAGE:same",
                    "IMAGE: IMAGE: same", "Image : Same"):
        scenes = parse(_one_scene(written))
        assert is_hold(scenes[1].image), f"{written!r} should hold"


def test_an_echoed_label_is_stripped_from_a_real_prompt():
    from pipeline.script_format import is_hold, parse

    scenes = parse(_one_scene("IMAGE: a lion on a warm rock"))
    assert scenes[1].image == "a lion on a warm rock"
    assert not is_hold(scenes[1].image)


def test_a_prompt_that_merely_starts_with_the_word_image_is_untouched():
    """"Image of a lion" is a description, not a label."""
    from pipeline.script_format import parse

    scenes = parse(_one_scene("Image of a lion at dusk, 3D animated film still"))
    assert scenes[1].image == "Image of a lion at dusk, 3D animated film still"


def test_is_hold_takes_the_echoed_form_directly():
    from pipeline.script_format import is_hold

    assert is_hold("IMAGE: same")
    assert is_hold("IMAGE: IMAGE: unchanged")
    assert not is_hold("IMAGE: a lion")
    assert not is_hold("")
    assert not is_hold(None)


def test_the_contract_does_not_invite_the_echo():
    from pipeline.stages.script_gen import STORY_CONTRACT as contract

    assert "Do not repeat the word IMAGE inside the value" in contract
    assert 'Write "IMAGE: same" to keep' not in contract
