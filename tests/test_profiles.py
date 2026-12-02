"""Structural guarantees every profile must meet.

The engineering profile shipped without a vertical sibling, so Shorts
failed at render time with a missing-module error rather than at test
time. These assertions close that class of gap for every future profile.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import profiles
from pipeline.config import LONGFORM, SHORTS
from pipeline.manifest import Scene

ROOT = Path(__file__).resolve().parent.parent
ALL_PROFILES = sorted(
    d.name for d in (ROOT / "profiles").iterdir()
    if d.is_dir() and (d / "__init__.py").exists()
)


def test_profiles_are_discovered():
    assert ALL_PROFILES, "no profiles found"
    assert "trading" in ALL_PROFILES
    assert "engineering" in ALL_PROFILES


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_profile_has_the_required_interface(name):
    p = profiles.load(name)
    for attr in ("PROFILE_NAME", "DEFAULT_VOICE", "style", "visuals"):
        assert hasattr(p, attr), f"{name} is missing {attr}"
    for fn in ("build_visual", "supports", "available_keys"):
        assert callable(getattr(p.visuals, fn)), f"{name}.visuals lacks {fn}"
    assert p.visuals.available_keys(), f"{name} implements no charts"


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_profile_supports_exactly_one_aspect(name):
    p = profiles.load(name)
    supported = [a for a in ("16:9", "9:16") if p.visuals.supports(a)]
    assert len(supported) == 1, (
        f"{name} claims {supported}; a profile renders one aspect so that "
        f"type scale and data density can be tuned for it"
    )


@pytest.mark.parametrize("name", [n for n in ALL_PROFILES if not n.endswith("_shorts")])
def test_every_longform_profile_has_a_vertical_sibling(name):
    """Shorts are cut from long-form, so every long-form profile needs one.

    Without this, Shorts fail at render time with a missing-module error.
    """
    p = profiles.load(name)
    if p.visuals.supports("9:16"):
        return
    sibling = f"{name}_shorts"
    assert sibling in ALL_PROFILES, (
        f"{name} renders 16:9 but profiles/{sibling}/ does not exist, "
        f"so `run.py <id> --stage shorts` cannot work for it"
    )
    assert profiles.load(sibling).visuals.supports("9:16")


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_profile_declares_hashtags(name):
    p = profiles.load(name)
    tags = getattr(p, "HASHTAGS", ())
    assert tags, f"{name} declares no hashtags"
    for t in tags:
        assert t.startswith("#"), f"{name}: {t!r} is missing its hash"
        assert " " not in t, f"{name}: {t!r} contains a space"


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_every_declared_chart_actually_renders(tmp_path, name):
    """A chart in available_keys() that cannot draw is a dead button."""
    from pipeline.recipes import get

    p = profiles.load(name)
    spec = SHORTS if p.visuals.supports("9:16") else LONGFORM
    recipe = "incident_log" if "engineering" in name else "fee_drag"
    # data/incidents.json is gitignored -- it holds a real incident log
    # -- so on a fresh checkout it does not exist and this test failed
    # on every CI run the project has ever had. The committed example
    # is what the test actually needs: something to draw.
    params = {}
    if recipe == "incident_log":
        from pipeline.recipes.incident_log import LOG_PATH
        if not LOG_PATH.exists():
            params["log"] = str(LOG_PATH.with_name("incidents.example.json"))
    data = get(recipe).export(**params)
    data["title"] = "Fixture"

    for key in p.visuals.available_keys():
        scene = Scene(index=1, text="A number, 42 of them.",
                      visual_spec={"data_key": key})
        out = tmp_path / f"{name}_{key}.png"
        p.visuals.build_visual(scene, data, spec, out)
        assert out.exists() and out.stat().st_size > 1000, (
            f"{name}.{key} produced nothing usable"
        )


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_style_exposes_what_stages_use(name):
    p = profiles.load(name)
    for attr in ("BACKGROUND", "INK", "INK_DIM", "ACCENT", "CHANNEL",
                 "DISCLAIMER", "DPI"):
        assert hasattr(p.style, attr), f"{name}.style lacks {attr}"
    assert callable(p.style.money)
    assert callable(p.style.rc_params)


# ---- a bad profile name must fail at creation, not three stages later --


def test_available_lists_every_profile_on_disk():
    assert set(profiles.available()) == set(ALL_PROFILES)


def test_an_unknown_profile_names_the_ones_that_exist():
    from pipeline.errors import ConfigError

    with pytest.raises(ConfigError) as exc:
        profiles.load("nosuchprofile")
    message = str(exc.value)
    assert "trading" in message and "engineering" in message


# ---- every profile must declare how YouTube should file its videos ----
# The category was hardcoded in upload.py, so switching topic left the
# video filed under the previous topic's category.

VALID_CATEGORIES = {"22", "24", "26", "27", "28"}


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_every_profile_declares_a_youtube_category(name):
    profile = profiles.load(name)
    category = getattr(profile, "YOUTUBE_CATEGORY_ID", None)
    assert category, f"{name} declares no YOUTUBE_CATEGORY_ID"
    assert category in VALID_CATEGORIES, f"{name}: {category} is not a id we use"


@pytest.mark.parametrize("name", ALL_PROFILES)
def test_every_profile_declares_a_language(name):
    assert getattr(profiles.load(name), "LANGUAGE", None)


# ---- the look is decided in one place ---------------------------------


def test_the_story_profiles_carry_a_3d_style():
    """Set here rather than left to the photographic default.

    The default fought the story contract, which was asking for a
    storybook illustration while the suffix appended "photographic".
    """
    import profiles

    for name in ("storyboard", "storyboard_shorts"):
        style = getattr(profiles.load(name), "IMAGE_STYLE", "")
        assert "3D animated" in style, f"{name} does not carry the style"


def test_the_contract_asks_for_the_same_look_as_the_profile():
    """Two sources that disagree is a prompt arguing with itself."""
    import profiles
    from pipeline.stages.script_gen import STORY_CONTRACT

    assert "3D animated film still" in STORY_CONTRACT
    assert "storybook illustration" not in STORY_CONTRACT
    assert "3D animated" in profiles.load("storyboard_shorts").IMAGE_STYLE


def test_the_contract_asks_for_a_story_that_stays_a_short():
    """About eighty-five seconds, which is the shape that performed.

    It asked for ninety seconds at twelve to eighteen words a scene
    until 2026-12-02, when the analytics scope finally worked and the
    numbers arrived: the best video on the channel was 19 scenes, 208
    words and 81 seconds, watched at 150%; the worst ran 105 seconds and
    was watched at 8%; and one published at 193 seconds, thirteen
    seconds past the point where YouTube stops treating a vertical video
    as a Short, so it never entered the feed that carries 82% of this
    channel's views.

    The picture budget still has to hold: the free allowance is counted
    in pictures, and a scene may hold the previous one.
    """
    import re

    from pipeline.stages.script_gen import STORY_CONTRACT

    found = re.search(r"Between (\d+) and (\d+) scenes", STORY_CONTRACT)
    assert found, "the contract no longer states a scene count"
    low, high = int(found.group(1)), int(found.group(2))

    # Scenes are no longer pictures. A scene may hold the previous
    # picture, so the budget is spent on NEW images, and the contract
    # asks for roughly half to two thirds of scenes to be new. The old
    # assertion multiplied every scene by two videos and would now
    # refuse a shape that fits comfortably.
    assert "IMAGE: same" in STORY_CONTRACT, (
        "the contract no longer offers a hold, so every scene costs a "
        "picture again and this budget no longer holds"
    )
    worst_case_new = high * 2 / 3        # the contract's upper guidance
    assert worst_case_new * 2 <= 45, (
        f"{high} scenes at two thirds new is {worst_case_new:.0f} pictures "
        f"a video, {worst_case_new * 2:.0f} a day, over what the free "
        f"allowance comfortably gives"
    )
    from pipeline.stages.script_gen import SHAPE_NUMBERS, WORDS_PER_SCENE

    # The numbers in the contract are derived from STORY_TARGET_SEC, so
    # assert they agree with it rather than restating them.
    assert f"{SHAPE_NUMBERS['seconds']} seconds of narration" in STORY_CONTRACT
    assert f"about {SHAPE_NUMBERS['words']} words" in STORY_CONTRACT
    assert f"About {WORDS_PER_SCENE} words a scene" in STORY_CONTRACT, (
        "the measured winner is 10.9 words a scene; the model wrote 23.7 "
        "when the contract allowed up to 18"
    )
    assert (low, high) == (SHAPE_NUMBERS["low"], SHAPE_NUMBERS["high"])
    assert "three minutes" in STORY_CONTRACT, (
        "the Shorts cliff is the hard limit and the model has to know it"
    )


# ---- who the channel is for -------------------------------------------


def test_the_audience_is_stated_not_inferred():
    """Roughly three adults to every two children.

    Inferred from hashtags it would flip the moment the tags were
    reordered for search, which is a reason to change tags, not a
    reason to change how stories are written.
    """
    import profiles
    from pipeline import content_safety as cs

    for name in ("storyboard", "storyboard_shorts"):
        profile = profiles.load(name)
        assert profile.AUDIENCE == "family"
        assert cs.for_children(profile) is True, (
            "two in five of the audience are children; the softening "
            "should still apply"
        )


def test_the_leading_tags_are_what_an_american_viewer_types():
    """YouTube shows the first three above the title.

    "#panchatantra" led until the channel was aimed at the United
    States, where almost nobody searches for it. It still belongs on
    the video -- it names the collection honestly -- but not in the
    three slots that have to do the finding.
    """
    import profiles

    tags = profiles.load("storyboard_shorts").HASHTAGS
    leading = tags[:3]
    assert "#storiesforkids" not in leading, "leads with who it is not for"
    assert "#panchatantra" not in leading, "leads with an unfamiliar word"
    assert "#fables" in leading
    assert "#panchatantra" in tags, "the collection must still be credited"


def test_the_schedule_is_in_the_audiences_timezone():
    """Not the operator's. The channel targets the United States."""
    from pipeline.config import CHANNEL_TZ, PUBLISH_SLOTS

    assert "America" in str(CHANNEL_TZ)
    hours = [h for h, _ in PUBLISH_SLOTS]
    assert all(10 <= h <= 21 for h in hours), (
        f"{hours} are not inside the windows the studies name"
    )


def test_the_contract_writes_for_both_halves():
    from pipeline.stages.script_gen import STORY_CONTRACT

    assert "adult who likes folk tales" in STORY_CONTRACT
    assert "a child should never be lost" in STORY_CONTRACT
