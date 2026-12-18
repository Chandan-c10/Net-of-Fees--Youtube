"""The same video in another language, without drawing it twice.

Pictures are the expensive part and a second language needs none of
them, so a Hindi edition of an English video costs a narration and a
render. Scene count is the contract: every picture, caption cue and
timing is keyed to a scene index.
"""

from __future__ import annotations

import pytest

from pipeline import translate
from pipeline.errors import ConfigError, StageError

ENGLISH = [
    "Two percent sounds tiny, yet over twenty years it takes a third.",
    "She saves five hundred dollars a month, every month.",
    "Without fees that is four point three million in twenty years.",
]
HINDI = [
    "दो प्रतिशत छोटा लगता है, पर बीस साल में एक तिहाई ले जाता है।",
    "वह हर महीने पाँच सौ डॉलर बचाती है।",
    "बिना फीस के बीस साल में यह तैंतालीस लाख होता है।",
]


def _answer(lines):
    return "\n".join(f"{i}. {t}" for i, t in enumerate(lines, 1))


def test_a_clean_translation_comes_back_in_order():
    out = translate.translate(ENGLISH, "hi", ask=lambda p: _answer(HINDI))
    assert out == HINDI


def test_the_prompt_fixes_the_line_count_and_protects_figures():
    prompt = translate.prompt_for(ENGLISH, translate.language("hi"))
    assert "exactly 3 lines" in prompt
    assert "Keep every number" in prompt
    assert "1. Two percent" in prompt, "the lines have to be numbered"


def test_a_missing_line_is_refused():
    """Each line is one picture; a merged pair silently shifts every
    picture after it against the words."""
    with pytest.raises(StageError, match="of 3 lines"):
        translate.translate(ENGLISH, "hi", ask=lambda p: _answer(HINDI[:2]))


def test_an_added_line_is_refused():
    with pytest.raises(StageError, match="beyond 3"):
        translate.translate(ENGLISH, "hi",
                            ask=lambda p: _answer([*HINDI, "एक और लाइन।"]))


def test_preamble_and_notes_are_ignored_not_counted():
    noisy = ("Sure! Here is the translation:\n\n" + _answer(HINDI)
             + "\n\nLet me know if you want changes.")
    assert translate.translate(ENGLISH, "hi", ask=lambda p: noisy) == HINDI


def test_an_echoed_answer_is_refused():
    """A model that cannot do the language returns the input. A Hindi
    voice reading English is worse than no Hindi edition."""
    with pytest.raises(StageError, match="not a Hindi translation"):
        translate.translate(ENGLISH, "hi", ask=lambda p: _answer(ENGLISH))


def test_one_echoed_line_is_warned_about_not_refused():
    mixed = [ENGLISH[0], HINDI[1], HINDI[2]]
    said = []

    class Log:
        def warning(self, msg):
            said.append(msg)

    out = translate.translate(ENGLISH, "hi", ask=lambda p: _answer(mixed),
                              log=Log())
    assert out == mixed
    assert said and "unchanged" in said[0]


def test_a_short_line_repeating_is_not_treated_as_an_echo():
    """Names and very short lines legitimately survive translation."""
    before = ["Pune.", "She saved.", "Two percent is the fee."]
    after = ["Pune.", "She saved.", "दो प्रतिशत फीस है।"]
    assert translate.looks_untranslated(before, after) == []


def test_nothing_to_translate_is_not_an_error():
    assert translate.translate([], "hi") == []


def test_an_unknown_language_says_what_it_knows():
    with pytest.raises(ConfigError, match="no language"):
        translate.language("fr")


def test_hindi_uses_a_hindi_voice():
    """Kokoro takes the language from the voice name's first letter, so
    the two cannot be chosen separately."""
    hi = translate.language("hi")
    assert hi.voice.startswith("h")
    assert hi.outro and hi.outro != "If that was useful, subscribe for more."


# ---- the sibling episode, end to end --------------------------------


def _english_episode(tmp_path, monkeypatch):
    """A rendered-looking English episode with pictures on disk."""
    import sys
    import types

    from pipeline import config
    from pipeline.manifest import Episode, Manifest, Scene

    monkeypatch.setattr(config, "EPISODES_DIR", tmp_path / "episodes")
    ep = Episode("fee-abc", config.EPISODES_DIR)
    ep.ensure_dirs()
    m = Manifest.new("fee-abc", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="What a 2% Fee Takes",
                     variant="money")
    m.scenes = [Scene(index=i + 1, text=t, visual_spec={},
                      image_prompt=f"picture {i + 1}", voice="chandan_en")
                for i, t in enumerate(ENGLISH)]
    for scene in m.scenes:
        scene.duration_sec = 4.0
    ep.save_manifest(m)
    pics = ep.dir / "sources"
    pics.mkdir(exist_ok=True)
    for i in range(1, len(ENGLISH) + 1):
        (pics / f"scene_{i:02d}.png").write_bytes(b"PICTURE")

    # The writer is stubbed: this test is about the wiring, not the model.
    fake = types.ModuleType("pipeline.stages.script_gen")
    fake.write_with_any_model = lambda prompt: _answer(HINDI)
    monkeypatch.setitem(sys.modules, "pipeline.stages.script_gen", fake)
    return ep, config


def test_the_sibling_has_translated_lines_and_the_same_pictures(
        tmp_path, monkeypatch, capsys):
    import argparse

    import run as cli

    _ep, config = _english_episode(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.config, "EPISODES_DIR", config.EPISODES_DIR)

    code = cli.cmd_translate(argparse.Namespace(
        id="fee-abc", to="hi", force=False, verbose=0))
    assert code == 0

    twin = cli._episode("fee-abc-hi")
    done = twin.load_manifest()
    assert [s.text for s in done.scenes] == HINDI
    assert done.title == "What a 2% Fee Takes", "the title is not re-languaged here"
    assert done.variant == "money", "the experiment kind carries over"
    assert all(s.voice.startswith("h") for s in done.scenes), "Hindi voice"
    assert all(s.duration_sec is None for s in done.scenes), (
        "Hindi takes a different time to say; the old timings must not carry"
    )

    pictures = sorted(p.name for p in (twin.dir / "sources").glob("*.png"))
    assert pictures == ["scene_01.png", "scene_02.png", "scene_03.png"], (
        "the pictures must be reused; redrawing them is the whole cost"
    )
    assert (twin.dir / "sources" / "scene_01.png").read_bytes() == b"PICTURE"


def test_it_refuses_to_clobber_an_existing_sibling(tmp_path, monkeypatch,
                                                   capsys):
    import argparse

    import run as cli

    _ep, config = _english_episode(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.config, "EPISODES_DIR", config.EPISODES_DIR)
    args = argparse.Namespace(id="fee-abc", to="hi", force=False, verbose=0)
    assert cli.cmd_translate(args) == 0
    assert cli.cmd_translate(args) == 0
    assert "already exists" in capsys.readouterr().out


def test_an_episode_with_no_scenes_is_refused(tmp_path, monkeypatch):
    import argparse

    import run as cli
    from pipeline import config as cfg
    from pipeline.manifest import Episode, Manifest

    monkeypatch.setattr(cfg, "EPISODES_DIR", tmp_path / "eps")
    monkeypatch.setattr(cli.config, "EPISODES_DIR", tmp_path / "eps")
    ep = Episode("empty-1", tmp_path / "eps")
    ep.ensure_dirs()
    ep.save_manifest(Manifest.new("empty-1", profile="storyboard_shorts",
                                  voice="chandan_en", title="X"))
    assert cli.cmd_translate(argparse.Namespace(
        id="empty-1", to="hi", force=False, verbose=0)) == 1
