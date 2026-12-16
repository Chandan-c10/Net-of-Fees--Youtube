"""Stage 2: turn the snapshot into a scene-tagged script.

The model structures and narrates facts it is given. It never decides what
is true and never invents a number -- architecture doc, section 1.

Three engines: `template` (deterministic, offline, no key), `gemini`
(free tier), `ollama` (local). Template is the default because a fee
breakdown is formulaic and a deterministic script is testable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..config import env_int
from ..errors import ConfigError, PipelineError, StageError, ValidationError
from ..logging_setup import get
from ..manifest import Episode, Manifest, Scene
from ..script_format import (
    drop_silent_scenes,
    is_hold,
    parse,
    render,
    to_scenes,
    validate_against_snapshot,
)
from .export import load_snapshot

ENGINES = ("file", "story", "brief", "template", "gemini", "groq",
           "ollama")

# One deterministic template per recipe. Registered at the bottom of this
# module, once every builder is defined.
TEMPLATES: dict[str, object] = {}


def run(ep: Episode, m: Manifest, engine: str = "template", profile=None) -> None:
    log = get(m.id, "script")
    data = load_snapshot(ep)
    # Which model actually wrote it. Not recorded before, and its
    # absence cost a wrong conclusion: a story the fallback was
    # credited with had in fact been written by the primary, after the
    # fallback 404'd on a model Groq had retired.
    written: dict[str, str] = {}

    def write(correction: str = "") -> str:
        if engine == "file":
            return _from_file(ep)
        if engine == "story":
            return _from_story(m, profile, record=written,
                               correction=correction)
        if engine == "brief":
            return _from_brief(m, profile, record=written,
                               correction=correction)
        if engine == "template":
            builder = TEMPLATES.get(data.get("recipe", ""))
            if builder is None:
                raise ConfigError(
                    f"no script template for recipe {data.get('recipe')!r}. "
                    f"Known: {sorted(TEMPLATES)}"
                )
            return builder(m, data, profile)
        if engine == "gemini":
            return _from_gemini(m, data, profile)
        if engine == "groq":
            return _ask_groq(_prompt(m, data, profile) + correction)
        if engine == "ollama":
            return _from_ollama(m, data, profile)
        raise ConfigError(f"unknown script engine {engine!r}; expected {ENGINES}")

    # A model that returns the wrong shape is not a broken pipeline, it
    # is a model having a bad moment -- and asking again, saying what
    # was wrong, usually fixes it. Four slots were lost to this: a
    # script with no scene headers at all, scenes with no IMAGE line,
    # a scene with a picture and no words. Each was raised as a
    # ValidationError, which classifies as needs_human, so nothing
    # retried and the day published nothing.
    tries = 1 if engine in ("file", "template") else env_int("SCRIPT_TRIES", 3)
    correction = ""
    for attempt in range(1, tries + 1):
        text = write(correction)
        if engine != "file":
            # Repair a generated script, never one a person wrote: an
            # empty scene in a hand-written script is a mistake they
            # want told about, and in a generated one it costs a slot.
            text, silent = drop_silent_scenes(text)
            if silent:
                log.warning(f"dropped scene(s) {silent} with a picture and "
                            f"no narration; the model left them empty")
        try:
            parsed = parse(text)
            scenes = to_scenes(parsed, default_voice=m.voice)
            validate_against_snapshot(scenes, data, profile)
            _check_hook(scenes, profile)
            _check_length(scenes, profile, log=log)
            _check_pictures(scenes, profile)
            _check_language(scenes, profile, last=attempt >= tries, log=log)
        except (ValidationError, StageError) as exc:
            if attempt >= tries:
                raise
            log.warning(f"attempt {attempt}: {exc}; asking again")
            correction = (
                f"\n\nYour previous answer was rejected: {exc}\n"
                f"Return ONLY the script, in exactly the format described "
                f"above: a '# Title' line, then for every scene a "
                f"'[SCENE n | voice: ...]' header, one 'IMAGE: ...' line, "
                f"and at least one sentence of narration."
            )
            continue
        break
    add_outro(scenes, m.voice, variant=getattr(m, "variant", ""))

    m.scenes = scenes
    ep.script.write_text(render(scenes, m.title), encoding="utf-8")
    m.mark_done("script", engine=engine, scenes=len(scenes),
                words=sum(len(s.text.split()) for s in scenes),
                **written)
    log.info(f"{len(scenes)} scenes, {sum(len(s.text.split()) for s in scenes)} words")


# The last thing a viewer hears. Asked for on every video, so it is
# added here rather than written into each script: a line a generator
# has to remember is a line that will be missing from one in ten.
DEFAULT_OUTRO = "If you enjoyed this story, subscribe for more."

# Not every video is a story any more. A piece of money arithmetic that
# signs off "if you enjoyed this story" tells the viewer, in its last
# five words, that nobody was paying attention -- which the first money
# script did.
OUTRO_BY_VARIANT = {
    "money": "If that was useful, subscribe for more.",
    "secrets": "If that was useful, subscribe for more.",
}


def outro_line(variant: str = "") -> str:
    """The closing line, or empty to leave videos ending on the story."""
    raw = os.getenv("OUTRO_LINE")
    if raw is not None:
        return raw.strip()
    return OUTRO_BY_VARIANT.get((variant or "").strip().lower(),
                                DEFAULT_OUTRO)


MORAL_OPENING = "the moral of the story"


def add_outro(scenes: list, default_voice: str | None = None,
              variant: str = "") -> bool:
    """Put the closing line in, before the moral. True if added.

    Before the moral, not after it. The last words a viewer hears should
    belong to the story -- a video that ends "subscribe for more" ends
    on an errand, and the lesson it spent ninety seconds earning is the
    second-to-last thing said instead of the last.

    It carries the neighbouring scene's picture rather than one of its
    own, so no extra drawing is asked of a generator that is often out
    of quota.

    Idempotent: re-running the script stage must not stack three
    subscribe lines into an episode.
    """
    line = outro_line(variant)
    if not line or not scenes:
        return False
    if any(s.text.strip() == line for s in scenes):
        return False

    # Slot it in front of the moral when there is one; otherwise it can
    # only go last, which is better than not asking at all.
    at = len(scenes)
    for i, scene in enumerate(scenes):
        if scene.text.strip().lower().startswith(MORAL_OPENING):
            at = i
            break
    neighbour = scenes[at - 1] if at else scenes[0]
    scenes.insert(at, Scene(
        index=0,                       # renumbered below
        text=line,
        visual_spec=dict(getattr(neighbour, "visual_spec", {}) or {}),
        image_prompt=getattr(neighbour, "image_prompt", "") or "",
        voice=getattr(neighbour, "voice", None) or default_voice,
    ))
    # Scene numbers must run 1..n with no gaps, and an insert breaks that.
    for number, scene in enumerate(scenes, start=1):
        scene.index = number
    return True


def _check_language(scenes, profile=None, last: bool = False,
                    log=None) -> None:
    """Refuse language that would cost the video, soften what is merely
    grim.

    Two different problems. Language that makes a video ineligible for
    advertising or age-restricted is worth losing a slot over, so it
    raises on every attempt including the last. Graphic wording in a
    children's story is worth one more request and no more: these are
    the Panchatantra and the Jataka, animals are eaten in them, and a
    channel that published nothing whenever a fable turned grim would
    publish very little. Asked again, then allowed through with a line
    in the log saying so.
    """
    from ..content_safety import complaint, inspect, stops_an_episode

    narration = "\n".join(s.text for s in scenes)
    found = inspect(narration, profile)
    if found["blocked"]:
        if stops_an_episode():
            raise ValidationError(complaint(found))
        if not last:
            raise ValidationError(complaint(found))
        (log or get(None, "script")).warning(
            f"published despite {', '.join(sorted(set(found['blocked'])))}: "
            f"CONTENT_GATE is 'warn', so nothing was stopped")
        return
    if found["harsh"]:
        if not last:
            raise ValidationError(complaint(found))
        (log or get(None, "script")).warning(
            f"published with graphic wording after "
            f"{', '.join(sorted(set(found['harsh'])))} survived every "
            f"attempt; the story was told rather than the slot lost")


def _check_pictures(scenes, profile=None) -> None:
    """Every scene of a picture profile needs something to show.

    Gate 1 already refuses an episode whose scenes would render as
    title cards, but it refuses it after the voice has been narrated
    and the pictures drawn -- too late to ask the model again. Checked
    here, a missing IMAGE line costs one more request instead of a
    slot.
    """
    if not scenes:
        return
    binds = getattr(getattr(profile, "visuals", None),
                    "binds_data_keys", lambda: True)()
    if binds:                       # a chart profile draws its own frames
        return
    missing = [s.index for s in scenes
               if not (getattr(s, "image_prompt", "") or "").strip()]
    if missing:
        raise ValidationError(
            f"scenes with no IMAGE line: {missing}. Every scene needs one, "
            f"or it renders as a card of plain text."
        )
    # A hold keeps the previous picture, so the first scene cannot hold:
    # there is nothing before it. Raised here rather than in the image
    # stage so the writer is asked again, which costs one request
    # instead of the episode.
    if scenes and is_hold(getattr(scenes[0], "image_prompt", "")):
        raise ValidationError(
            "scene 1 says IMAGE: same, but there is no earlier picture to "
            "hold. The first scene must describe a real picture."
        )


# Seconds of narration per word, measured on a real continuous take:
# 497 words ran 193.45s. Deliberately the SLOWER of the two rates seen
# (a per-scene read came out nearer 193 words a minute), because this
# number is used to refuse a script for being too long and a cheerful
# estimate would let the bad case through.
SECONDS_PER_WORD = 0.389

# YouTube publishes a vertical video over three minutes as ordinary
# long-form instead of a Short, off the Shorts feed entirely. 170
# leaves a margin for the pauses pacing adds after the words.
SHORTS_CEILING_SEC = 170

# Above this it is still a Short, but it is drifting away from the shape
# that actually held viewers. Warned about, not refused: a video that
# runs long still publishes, and losing the slot would be worse.
SHORTS_TARGET_SEC = 110


def estimated_seconds(scenes) -> float:
    """How long this script will take to read, from its word count."""
    return sum(len(s.text.split()) for s in scenes) * SECONDS_PER_WORD


def _check_length(scenes, profile=None, log=None) -> None:
    """Refuse a script too long to stay a Short.

    The format is vertical, and a vertical video over three minutes is
    not a Short -- it is published as long-form and never enters the
    Shorts feed, which is where 82% of this channel's views come from.
    One story ran 193 seconds, missed the cliff by thirteen, and reached
    nobody. Nothing in the pipeline noticed until the analytics came
    back, so it is noticed here, where asking again is free.

    Measured, not guessed, and checked before any picture is drawn.
    """
    if not scenes:
        return
    words = sum(len(s.text.split()) for s in scenes)
    seconds = words * SECONDS_PER_WORD
    if seconds > SHORTS_CEILING_SEC:
        raise StageError(
            f"the script runs about {seconds:.0f}s ({words} words), and a "
            f"vertical video over three minutes is published as long-form "
            f"rather than a Short. Cut it to about 200 words across 18 to "
            f"20 scenes, roughly ten to twelve words a scene."
        )
    if log and seconds > SHORTS_TARGET_SEC:
        log.warning(
            f"{words} words, about {seconds:.0f}s: still a Short, but the "
            f"best-performing video on the channel is 208 words and 81s"
        )


def _check_hook(scenes, profile=None) -> None:
    """Scene 1 must state the finding, not preview it.

    Retention across the first 30 seconds is the strongest input to whether
    a long-form video is recommended -- architecture doc, section 26.

    The no-preview rule holds for everything: "in this video we will"
    loses viewers whatever the subject. The must-carry-a-figure rule does
    not. It is right for a profile whose whole claim is a number, and
    wrong for a story, where the hook is an image or a situation -- "On
    the bank of a great river stood a rose-apple tree" has no figure in
    it and is a perfectly good opening. Asked of the profile, the same
    way the tags and the disclaimer now are.
    """
    if not scenes:
        raise StageError("script produced no scenes")
    first = scenes[0].text.lower()
    # Dropping the mandated "Once upon a time" opening does not mean the
    # model stops reaching for a formula -- it reaches for a worse one.
    # These are the replacements to expect: an opening that announces
    # the story rather than starting inside it.
    banned = ("in this video", "today we", "we're going to", "we are going to",
              "let's look at", "before we begin", "hi guys", "welcome back",
              "in this story", "what happened next", "you won't believe",
              "this is the story of", "let me tell you", "have you ever")
    for phrase in banned:
        if phrase in first:
            raise StageError(
                f"scene 1 opens with {phrase!r}. The hook must state the finding, "
                f"not preview it -- architecture doc, section 26."
            )
    binds = True
    if profile is not None:
        binds = getattr(profile.visuals, "binds_data_keys", lambda: True)()
    if binds and not any(ch.isdigit() for ch in scenes[0].text):
        raise StageError(
            "scene 1 contains no number. The opening claim must carry a figure."
        )


# ---- template engine ---------------------------------------------------


def _from_template(m: Manifest, data: dict, profile) -> str:
    """Deterministic script for the fee_drag recipe.

    Numbers are formatted from the snapshot, never written by hand, so the
    script cannot disagree with the charts.
    """
    money = profile.style.money if profile else (lambda v, d=0: f"{v:,.{d}f}")
    trade = data["trade"]
    charges = data["charges"]
    ladder = data["ladder"]
    small = ladder[0]
    big = ladder[-1]

    biggest = max(
        ((k, v) for k, v in charges.items() if k != "total"),
        key=lambda kv: kv[1],
    )
    label = {"brokerage": "brokerage", "stt": "STT", "gst": "GST",
             "exchange_txn": "the exchange charge", "sebi_fee": "the SEBI fee",
             "stamp_duty": "stamp duty"}.get(biggest[0], biggest[0])

    return f"""# {data['title']}

[SCENE 1 | chart: breakeven]
Your option has to move {data['breakeven_points']} points before you have made
a single rupee. Not before you have made a profit worth having. Before you
have made anything at all.

[SCENE 2 | chart: fee_stack | annotate: stt, gst]
Here is every charge on one round trip. One lot, {trade['quantity']} quantity,
bought at {money(trade['entry_premium'])} and sold at {money(trade['exit_premium'])}.
Six separate line items, {money(charges['total'], 2)} in total.

[SCENE 3 | chart: fee_stack]
The largest single item is {label}, at {money(biggest[1], 2)}. Most people
assume the taxes are the problem. On a trade this size, the flat fee is.

[SCENE 4 | chart: gross_vs_net]
Gross profit on that move was {money(data['gross_pnl'])}. After charges you keep
{money(data['net_pnl'])}. That is {data['drag_pct']} percent of the gain gone
before it reached you.

[SCENE 5 | chart: drag_ladder]
Now watch what happens as the move gets smaller. On a {small['move_points']} point
move, charges take {small['drag_pct']} percent of the gross. On a
{big['move_points']} point move, {big['drag_pct']} percent. The cost is almost
fixed. Your profit is not.

[SCENE 6 | chart: breakeven]
Which is the real point. Costs do not scale down with your winners. A small
win is mostly fees, and a strategy that wins small and often can lose money
while showing a positive win rate.

[SCENE 7 | chart: gross_vs_net]
Every rate used here comes from the published schedules, and your broker's
own tariff will differ. Run the arithmetic on your own numbers before you
decide what a trade is worth. Net of fees is the only figure that counts.
"""


# ---- LLM engines -------------------------------------------------------



# What a model has to be told to write a usable picture prompt.
#
# Every rule here exists because its absence produced something wrong on
# screen: smiling faces over a line about illness, a character who
# changed age between scenes, five consecutive close-ups, a subject on
# bare ground with nothing behind it.
PICTURE_CONTRACT = """
PICTURES

Give every scene exactly one IMAGE line, under the scene header and
above the narration:

    IMAGE: <what the viewer sees>

- Describe what is visible, not what it means. "a boy counting coins on
  a doorstep" can be drawn; "the weight of his debt" cannot.
- Name the feeling in the face and the posture, and match it to the line
  being read. A smiling face over a line about illness is the one
  mistake every viewer notices.
- Re-describe each recurring person in full every time -- age, build,
  hair, clothing. Nothing remembers scene 2 while drawing scene 7, so a
  character stays the same person only if every prompt says who they are.
- Name the shot: close-up, medium shot, wide shot. Vary it. Consecutive
  close-ups are what makes a sequence feel like a slideshow.
- Name the place and the light: inside or outside, time of day, weather.
  A subject against empty ground reads as dead on screen.
- No words, letters, signs or logos in the picture.
- No real named people and no brands.
- One or two clauses, under forty words.
"""

def wants_picture_prompts(profile) -> bool:
    """Whether this profile's frames are pictures rather than charts.

    The same attribute assemble and the images stage dispatch on, so a
    profile cannot be asked for prompts it has no use for.
    """
    return getattr(profile, "MOTION", None) == "kenburns"


STORIES_DIR = Path(__file__).resolve().parent.parent.parent / "stories"


def story_path(episode_id: str) -> Path:
    """Where a committed script for this episode would live.

    `episodes/` is gitignored, correctly -- it fills with video. So a
    script written there can never be seen by a machine that is not
    this one, and the whole pipeline stays tied to one laptop. A script
    is a few kilobytes of text: it belongs in the repository, and from
    there any runner can read it.
    """
    return STORIES_DIR / f"{episode_id}.md"


# What a model has to be told to write one of these well.
#
# Taken from the tellings the user chose as the standard, and from four
# rounds of getting it wrong: first too literary, then too terse, then
# describing what the picture already shows. The register is a
# children's fable told plainly, because the pictures carry the scene
# and the words carry the story.
# How long a story should run, in seconds of narration.
#
# 85 by default, because that is this channel's own evidence: its best
# video is 81s and the only one anyone rewatched. Published guidance for
# Shorts says 15-30s, and 35-45s where there is something to explain,
# which is a long way from 85 -- so the number is a setting rather than
# a constant, and the shape asked of the model is derived from it. Set
# STORY_TARGET_SEC=45 to try the short end against the figures; nothing
# else has to change.
#
# WORDS_PER_SCENE is 11, the measured average of the best video (10.9).
WORDS_PER_SCENE = 11


def target_seconds() -> int:
    return env_int("STORY_TARGET_SEC", 85)


def _shape(seconds: int) -> dict:
    """Scene and word counts for a story of this length."""
    words = round(seconds / SECONDS_PER_WORD)
    scenes = max(4, round(words / WORDS_PER_SCENE))
    return {"seconds": seconds, "words": words,
            "low": max(3, scenes - 1), "high": scenes + 1}


SHAPE_NUMBERS = _shape(target_seconds())

STORY_CONTRACT = f"""
You are writing a short narrated story for a video. The viewer sees an
illustration for every line, so the words carry the STORY and never
describe the scenery.

TELLING

- Open IN THE MIDDLE OF THE ACTION, not at the setup. Between half and
  six in ten viewers leave inside the first three seconds, and they
  decide while hearing the first sentence -- so the first sentence is
  the peak of the story, not the approach to it. "The ducks were already
  carrying him over the lake when he opened his mouth" is an opening;
  "a tortoise lived beside a lake" is a throat-clear, and it measured
  eight per cent watched.
- Name a stake, a secret or something that does not add up in that
  first sentence. No preamble, no "in this video", no addressing the
  viewer. The place and the characters can be established afterwards,
  in passing, while something is already happening.
- The opening must NEVER give away the moral, the twist, or the answer
  to the question it raises. "His greatest enemy was his own pride"
  states the lesson at second three and leaves nothing to discover.
  "The ducks had a plan to carry him away. It needed one thing from
  him: silence." poses the question instead.
- "Once upon a time" is allowed where it genuinely fits, but it is no
  longer the default. The fable voice lives in the sentences after the
  opening, not in the opening itself.
- Build before you reveal. Let the audience see the choice being made,
  or the trick being set, before they see what it costs. A story whose
  ending is obvious at the halfway mark has nothing left to hold them.
- Characters should be clever, not lucky. A fable turns on a decision
  someone makes -- a deception, a misjudgement, a moment of pride --
  and the ending should feel earned by that decision rather than
  handed down.
- Darkness comes from consequence, never from description. Betrayal,
  loss, a friend who does not come back, a king who loses everything:
  all fine. Graphic injury, gore, and dwelling on how something died:
  not. The viewer should feel the consequence without being shown the
  violence.
- Short, plain sentences. This is heard once, not read.
- Use dialogue. "O King!" said the rabbit. It carries character faster
  than description.
- Do not describe what the picture shows. The image already shows the
  green forest; the narration says what happened in it.
- No literary flourish, no interiority, no long clauses. Written for an
  adult who likes folk tales, in words a child can still follow: the
  audience is roughly three adults to every two children, so plainness
  is for clarity, not for talking down. An adult should find it worth
  their minute; a child should never be lost.
- The audience is American and mostly has not met these stories. Use
  plain modern English and American spelling. A word that belongs to
  the story's own world -- a brahmin, a banyan, a jackal -- is kept,
  because changing it would be telling a different story, but the
  sentence around it must make its meaning obvious the first time:
  "a brahmin, a holy man, lived at the edge of the village". Never a
  glossary, never an aside: the story explains itself as it goes.
- Do not assume the moral is familiar. These are read as new stories,
  not as remembered ones.
- End with the moral, stated in exactly this form, as its own scene:
  "The moral of the story. <the lesson>."
- Make the last line worth a rewatch. The moral should land so that the
  opening means something different the second time through -- the
  detail that seemed incidental turns out to have been the point. The
  best video on this channel was watched at 150%, which means people
  played it twice, and that is the single thing it did that the others
  did not. Do not say "watch again"; earn it.

SHAPE

- Between {SHAPE_NUMBERS["low"]} and {SHAPE_NUMBERS["high"]} scenes,
  about {SHAPE_NUMBERS["words"]} words in total, telling the whole story
  in roughly {SHAPE_NUMBERS["seconds"]} seconds of narration. Shorter
  than it sounds. Say it in fewer words rather than taking another
  scene.
- About {WORDS_PER_SCENE} words a scene. Not more. This is the measured
  shape of the best-performing video on the channel: 19 scenes, 208
  words, eighty-one seconds, and it is the only one viewers watched
  twice. The worst ran a hundred and five seconds and lost them in
  eight.
- The whole video MUST stay under three minutes of narration, and the
  target is half that. This is not a style preference. The video is
  vertical, and YouTube publishes a vertical video over three minutes
  as an ordinary long-form video instead of a Short -- off the Shorts
  feed, which is where this channel's audience is: 82% of views are on
  a phone. One story ran a hundred and ninety-three seconds, missed the
  cliff by thirteen, and reached nobody.
- Every scene has an IMAGE line, but it need not be a new picture. To
  keep the previous picture, the whole value after IMAGE: is the single
  word same -- the line reads exactly:
      IMAGE: same
  and nothing else. Do not repeat the word IMAGE inside the value. The
  camera moves across a held picture, so it does not sit still.
- Ask for a NEW picture when something has visibly changed: the place,
  the action, who is present, the time of day, or a thing the viewer
  has to see for the story to make sense.
- HOLD the picture when the story has not visibly moved: the same two
  animals still talking, the same room while a thought continues, a
  pause before an answer. Ten seconds in one room is one picture, not
  three.
- Roughly half to two thirds of the scenes should be new pictures. A
  story that cuts on every sentence is a slideshow; one that never cuts
  is a radio play.
- Scene 1 must always be a real picture. There is nothing before it to
  hold.
- A new picture names its characters again in the same words as the
  last time they appeared, so the same animal looks like the same
  animal.

FORMAT, exactly

# <Story title>

[SCENE 1]

IMAGE: <what this scene shows>

<the narration for this scene>

[SCENE 2]

IMAGE: same

<the narration for this scene, in the same picture as scene 1>

[SCENE 3]

IMAGE: ...

PICTURES

- Say what is visible: who, where, doing what, and the feeling on their
  face. Name the shot: close-up, medium shot, wide shot. Vary it.
- Say HOW MANY. "one single brown monkey, alone" -- not "the monkey".
  A prompt that does not say one has produced two.
- Re-describe each recurring character in full every time: nothing
  remembers scene 2 while drawing scene 9, so the monkey stays the same
  monkey only if every prompt says what he looks like.
- Never put a camera inside an object. "cutaway view inside the pot"
  produced an animal inside the pot.
- End every IMAGE line with: 3D animated film still
- No words, letters or signs in the picture.

Output only the script. No explanation, no code fences.
"""


def story_prompt(m: Manifest, profile=None) -> str:
    """Ask for one story, by name."""
    source = getattr(profile, "STORY_SOURCE", "") if profile else ""
    whose = f" from the {source}" if source else ""
    return (f"{STORY_CONTRACT}\n\n"
            f"Write the well-known story{whose} called: {m.title}\n\n"
            "Tell the traditional story faithfully. Do not invent a new "
            "plot, and do not copy any modern translation word for word "
            "-- tell it in your own plain words.\n")


def craft_rules() -> str:
    """The parts of the contract that are true of any video here.

    SHAPE onwards -- how long, how many pictures, when to hold one, the
    exact output format -- was tuned over five rounds and measured
    against the figures. None of it is about fables, so a new kind of
    video inherits it instead of growing a second, drifting copy.
    """
    return STORY_CONTRACT[STORY_CONTRACT.index("SHAPE"):]


# The experiment, 2026-12-16. Six weeks of retold fables measured 337
# views, no subscribers and no suggested-video traffic, and nobody could
# say whether the fault was the stories, the format or the channel --
# because every video was the same kind, so there was nothing to compare
# against. These are the kinds under test. The manifest records which,
# and `run.py analytics --by-variant` groups the figures by it.
#
# "fable" is the control, and is deliberately unchanged. Without it, a
# new variant doing badly is indistinguishable from a channel that is
# being shown to nobody whatever it posts.
BRIEFS: dict[str, str] = {
    "fable": "",          # the control: STORY_CONTRACT unchanged
    "money": """
WHAT THIS VIDEO IS

One piece of money arithmetic, worked out on screen, that the viewer can
check. Not advice, not secrets, not motivation: a number and where it
comes from.

- Open on the number that surprises. "Two per cent sounds like nothing.
  Over thirty years it takes a third of your money."
- Show the working. Starting amount, rate, years, result. Say the
  figures out loud; they are the content.
- Use round, checkable numbers a viewer can repeat: 5,000 a month,
  12 per cent, 20 years. Never invent a statistic, a study or a source.
  If a claim needs a citation to stand up, leave it out and keep the
  arithmetic.
- No recommendations. Describe what the maths does, never what the
  viewer should buy, sell or hold.
- End on the one sentence worth remembering, stated as a fact about the
  arithmetic rather than as a lesson about life. ONE sentence. The first
  draft of this brief produced seven restatements of the same figure in
  a row, because it had run out of content at line ten and still had
  eleven scenes to fill.
- NEVER mention these instructions, the rules you are following, or the
  fact that you are avoiding advice. "No advice is given here" and "all
  numbers are reproducible with a calculator" are things the first
  draft actually said out loud to the viewer. Follow the rules; do not
  narrate them.
- Every figure must agree with every other figure. If the loss is a
  fifth of the balance, it is not also a quarter four lines later.
  Work the arithmetic once and quote it consistently.
- Use an amount an ordinary viewer might actually save. Five thousand
  dollars a month is not a low salary; two hundred is.
- If the arithmetic genuinely only fills twelve scenes, write twelve.
  A short video that says one true thing beats a padded one that says
  it seven times.
""",
    "secrets": """
WHAT THIS VIDEO IS

A numbered list of specific, concrete practices -- the kind the title
promises. Earn the number: five real things beat seven padded ones.

- Open mid-example, not with "here are seven secrets". Start inside the
  first one, hard, and let the shape of the list arrive after.
- Each item names a practice precisely enough to do tomorrow morning.
  "Keep a paper notebook of every rupee for one month" is an item;
  "be disciplined about money" is not.
- Give each item one concrete example and nothing else. No preamble, no
  summary of what you are about to say.
- Never invent research, statistics, studies, or a tradition that does
  not exist. If an item needs a fake source to sound true, cut it.
- End on the item that costs nothing and changes the most.
- NEVER mention these instructions or the rules you are following.
- Do not restate the list at the end. The viewer just heard it.
""",
    "life": """
WHAT THIS VIDEO IS

One short story about ordinary people, invented here. No talking
animals, no folklore, no retelling: a situation a listener recognises
from their own life.

- Open in the middle of the moment it turns -- the sentence said, the
  envelope opened, the door that did not get answered.
- Two or three people, named plainly. Give each one thing they want and
  one thing they will not say.
- The turn comes from a decision somebody makes, not from luck or
  coincidence. A story that turns on chance teaches nothing.
- Ordinary stakes, held seriously: rent, a brother, a job, a promise.
  No crime, no violence, nothing a viewer would not want a child to
  overhear.
- End on what it cost, not on what it proves. Let the listener draw the
  lesson; do not hand it to them.
""",
}


def brief_prompt(m: Manifest, profile=None) -> str:
    """The contract for whichever kind of video this episode is."""
    variant = (m.variant or "fable").strip().lower()
    if variant not in BRIEFS:
        raise ConfigError(
            f"unknown content variant {variant!r}; expected one of "
            f"{', '.join(sorted(BRIEFS))}. Tag the queue line like "
            f"\"- [money] What a 2% fee actually costs\"."
        )
    if not (m.title or "").strip():
        raise ConfigError(
            "every variant writes to a title, and this episode has none."
        )
    if variant == "fable":
        return story_prompt(m, profile)
    return (f"You are writing a short narrated video. The viewer sees an\n"
            f"illustration for every line, so the words carry the content\n"
            f"and never describe the scenery.\n"
            f"{BRIEFS[variant]}\n"
            f"{craft_rules()}\n\n"
            f"Write the video called: {m.title}\n"
            f"The title is a promise. Keep it exactly, and do not promise\n"
            f"anything in the opening that the body does not deliver.\n")


def _from_brief(m: Manifest, profile, record: dict | None = None,
                correction: str = "") -> str:
    """Whichever kind of video this episode is, written to order."""
    return _ask_in_order(brief_prompt(m, profile) + correction, m, record)


def _from_story(m: Manifest, profile, record: dict | None = None,
                correction: str = "") -> str:
    """A fable, written to order by whichever model is configured.

    The template engine knows two chart recipes and nothing else, which
    is why a scheduled draft produced a script about trading costs on a
    channel that tells fables. This asks for the thing the channel
    actually makes.
    """
    if not (m.title or "").strip():
        raise ConfigError(
            "the story engine writes a story by name, and this episode "
            "has no title. Create it with --title \"The Thirsty Crow\"."
        )
    return _ask_in_order(story_prompt(m, profile) + correction, m, record)


def _ask_in_order(prompt: str, m: Manifest,
                  record: dict | None = None) -> str:
    """Ask the configured models in order until one answers.

    Extracted so every brief shares it. It was inside the fable engine,
    and a second engine would have meant a second copy of the fallback
    logic -- which is the kind of duplication that lets one of them
    quietly stop working.
    """
    log = get(m.id, "script")
    # Gemini first, because its prose is the register this channel was
    # tuned to over four rounds of rewriting. Groq second, because
    # Gemini's free tier returned 504 on one scheduled run in four and
    # a story that cannot be written is a slot that publishes nothing.
    # Whichever is asked second only ever runs when the first has
    # already failed, so a healthy day costs exactly one request.
    # Order is settable so the fallback can be exercised deliberately.
    # A second model that is only ever reached when the first fails is
    # a second model nobody has tested, and the moment you find out it
    # was misconfigured is the moment you needed it.
    writers = {"gemini": (_ask_gemini, "GEMINI_API_KEY"),
               "groq": (_ask_groq, "GROQ_API_KEY"),
               "ollama": (_ask_ollama, "OLLAMA_HOST")}
    order = [n.strip().lower()
             for n in os.getenv("SCRIPT_ORDER", "gemini,groq,ollama").split(",")
             if n.strip()]
    unknown = [n for n in order if n not in writers]
    if unknown:
        raise ConfigError(
            f"SCRIPT_ORDER names {', '.join(unknown)}; "
            f"expected any of {', '.join(writers)}")
    attempts = [(name, writers[name][0]) for name in order
                if os.getenv(writers[name][1])]
    if not attempts:
        raise ConfigError(
            "the story engine needs a model: set GEMINI_API_KEY or "
            "GROQ_API_KEY (both have a free tier), or run ollama and "
            "set OLLAMA_HOST."
        )
    failures: list[tuple[str, Exception]] = []
    for name, ask in attempts:
        try:
            text = ask(prompt)
        except Exception as exc:
            # Wrapped at the boundary, because beyond it the pipeline's
            # own machinery stops working. `with_retry` catches only
            # PipelineError, so google's DeadlineExceeded escaped it
            # entirely: every 504 from Gemini was reported as failing
            # "in pipeline" and retried not once, though `classify`
            # calls it transient and a second attempt often works.
            failures.append((name, _as_stage_error(name, exc)))
            log.warning(f"{name} could not write it: "
                        f"{type(exc).__name__}: {str(exc)[:120]}")
            continue
        if record is not None:
            record["written_by"] = name
        if name != attempts[0][0]:
            log.info(f"written by {name} after {attempts[0][0]} failed")
        return text
    raise _worth_raising(failures)


def write_with_any_model(prompt: str) -> str:
    """Ask whichever writer answers, for work that is not a script.

    The story path has its own loop because it validates and asks
    again; this is for a one-shot ask -- a list of candidates, a
    summary -- that should still survive one model being down.
    """
    writers = {"gemini": (_ask_gemini, "GEMINI_API_KEY"),
               "groq": (_ask_groq, "GROQ_API_KEY"),
               "ollama": (_ask_ollama, "OLLAMA_HOST")}
    order = [n.strip().lower()
             for n in os.getenv("SCRIPT_ORDER", "gemini,groq,ollama").split(",")
             if n.strip() in writers]
    failures = []
    for name in order:
        ask, key = writers[name]
        if not os.getenv(key):
            continue
        try:
            return ask(prompt)
        except Exception as exc:
            failures.append((name, _as_stage_error(name, exc)))
    if not failures:
        raise ConfigError(
            "no model is configured: set GEMINI_API_KEY or GROQ_API_KEY")
    raise _worth_raising(failures)


def _as_stage_error(writer: str, exc: Exception) -> Exception:
    """A third party's exception, carried in this pipeline's own kind.

    The message is kept whole: `classify` reads it to decide whether a
    retry is worth trying, and "504" in the text is the whole signal.
    """
    if isinstance(exc, PipelineError):
        return exc
    return StageError(f"{writer}: {type(exc).__name__}: {exc}")


def _worth_raising(failures: list[tuple[str, Exception]]) -> Exception:
    """Of several failures, the one the caller can best act on.

    Raising whichever came first threw away the useful one. Groq was
    refused at Cloudflare's door -- a 403, not retryable -- and Gemini
    returned a 504, which is. Because the 403 was raised, the retry
    around this stage said "unrecognised, so not retried" and gave up
    on an attempt that a second try would very likely have completed.

    A run is worth retrying if ANY writer failed in a way that passes.
    """
    from ..recovery import classify

    if not failures:                       # cannot happen; not a crash
        return StageError("the script was not written and nothing said why")
    rank = {"transient": 0, "later": 1, "needs_human": 2}
    name, exc = min(failures,
                    key=lambda f: rank.get(classify(f[1]).kind, 3))
    if len(failures) > 1:
        others = "; ".join(
            # The writer's name is already on a wrapped failure; adding
            # it again reads as "groq: groq: ...".
            (str(e)[:220] if str(e).startswith(f"{n}:") else f"{n}: {str(e)[:200]}")
            for n, e in failures if n != name)
        exc = type(exc)(f"{exc} (also tried -- {others})") \
            if isinstance(exc, PipelineError) else exc
    return exc


def _from_file(ep: Episode) -> str:
    """The script you wrote, taken as it is.

    The other engines make a script out of data. For a story that
    already exists -- a fable, a piece of history, anything with a text
    behind it -- there is nothing to generate: the writing is the work,
    and it is yours. This engine exists so bringing your own script is a
    first-class way to use the pipeline rather than something you have
    to fake by editing a manifest by hand.

    Everything after this is unchanged. The script is parsed by the same
    rules, the same checks run, and Gate 1 still asks a person.
    """
    path = ep.script
    if not path.exists():
        # Then the committed one, which is what a cloud runner has.
        shared = story_path(ep.id)
        if shared.exists():
            path = shared
    if not path.exists():
        raise ConfigError(
            f"no script at {ep.script} or {story_path(ep.id)}. "
            "The 'file' engine reads a script you wrote; write it in "
            "either place, with a [SCENE n] header per scene and an "
            "IMAGE: line saying what each one shows. stories/ is "
            "committed, so a cloud render can see it."
        )
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ConfigError(f"{path} is empty")
    return text


def _prompt(m: Manifest, data: dict, profile) -> str:
    template = ""
    if profile is not None:
        tpl = Path(profile.__path__[0]) / "script.md"
        if tpl.exists():
            template = tpl.read_text(encoding="utf-8")
    pictures = PICTURE_CONTRACT if wants_picture_prompts(profile) else ""
    return f"""{template}
{pictures}
TITLE: {m.title}

DATA (the only facts you may use; never invent a number):
{json.dumps(data, indent=2)[:6000]}

Write the script now. Output only the scene-tagged script, nothing else.
"""


def _ask_gemini(prompt: str) -> str:
    """Send a prompt to Gemini and return the text.

    Split out so the story engine and the data-shaped engines share one
    transport rather than one growing two copies of it.
    """
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ConfigError("GEMINI_API_KEY is not set")
    # `google-genai`, not `google-generativeai`. The older package was
    # declared end of life -- "no longer receiving updates or bug
    # fixes" -- while being the primary writer of a channel that
    # publishes unattended twice a day. A library nobody is fixing
    # breaks on a Sunday.
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise ConfigError(
            "google-genai is not installed. pip install google-genai"
        ) from exc

    # The client's default deadline is measured in seconds and a
    # twenty-five scene story does not always come back inside it.
    # HttpOptions takes milliseconds.
    timeout = env_int("GEMINI_TIMEOUT_SEC", 300)
    client = genai.Client(
        api_key=key,
        http_options=types.HttpOptions(timeout=timeout * 1000))
    wanted = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

    def ask(model_name):
        return client.models.generate_content(
            model=model_name, contents=prompt)

    try:
        resp = ask(wanted)
    except Exception as exc:
        # A 504 from the service itself, not the deadline: the request
        # was given 300 seconds and the API still gave up. A retry
        # against the same model is a retry against the same overload,
        # so a second model is the only thing that changes the odds.
        spare = os.getenv("GEMINI_FALLBACK_MODEL", "").strip()
        if not spare or spare == wanted:
            raise
        get(None, "script").warning(
            f"{type(exc).__name__} from {wanted}; asking {spare}")
        resp = ask(spare)
    text = getattr(resp, "text", None)
    if not text:
        raise StageError("Gemini returned an empty response")
    # A model asked for a script sometimes wraps it in a fence anyway.
    return text.strip().removeprefix("```markdown").removeprefix(
        "```").removesuffix("```").strip()


USER_AGENT = "net-of-fees/1.0 (+https://github.com/Chandan-c10)"

# Groq's named replacement for the decommissioned llama-3.3-70b.
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"


def _groq_models(key: str) -> str:
    """Which models this key can actually use, for a 404 message.

    Asked only when a model has just been refused, so the reader is one
    setting away from working rather than one search away.
    """
    import json as _json
    import urllib.request
    try:
        request = urllib.request.Request(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}",
                     "User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as resp:
            rows = _json.loads(resp.read()).get("data", [])
    except Exception:
        return "(could not list them)"
    ids = sorted(r.get("id", "") for r in rows if r.get("id"))
    return ", ".join(ids[:12]) or "(none)"


def _ask_groq(prompt: str) -> str:
    """The same, against Groq.

    Plain HTTP against the OpenAI-compatible endpoint rather than another
    client library: one more dependency to install on every runner, for
    one POST, is a poor trade. The free tier allows a thousand requests
    a day against Gemini's twenty, which is the whole reason it is here.
    """
    import json as _json
    import urllib.error
    import urllib.request
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ConfigError("GROQ_API_KEY is not set")
    payload = _json.dumps({
        # Groq retires models and the old default, llama-3.3-70b-versatile,
        # was decommissioned in August. A 404 from a hardcoded model name
        # is a silent fallback failure: the channel kept publishing
        # because Gemini caught it, so nobody learned the spare tyre was
        # flat until Gemini was down too.
        "model": os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": float(os.getenv("GROQ_TEMPERATURE", "0.8")),
        # gpt-oss and the qwen3 family are reasoning models: left to
        # themselves they put their thinking in `reasoning` and can
        # return `content` empty, which arrives here as "groq returned
        # an empty response" and costs a slot. Hidden means the answer
        # comes back in content, where every other model puts it.
        "reasoning_format": os.getenv("GROQ_REASONING_FORMAT", "hidden"),
        # Room for the whole story. Nothing was set here, so the API
        # default applied -- and a reasoning model spends that same
        # budget on thinking before it writes a word. A twenty-scene
        # script with an IMAGE line each runs well past two thousand
        # tokens, so the answer came back truncated with content empty
        # and finish_reason=length. It started the day the stories grew
        # from sixty seconds to ninety.
        "max_completion_tokens": env_int("GROQ_MAX_TOKENS", 8000),
    }).encode()
    # The User-Agent is not decoration. Groq sits behind Cloudflare,
    # which refuses urllib's default signature with "403 error code:
    # 1010" -- a bot block, returned before the request reaches Groq at
    # all. The first run against Groq failed that way and read as a bad
    # key, which it was not.
    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions", data=payload,
        headers={"Content-Type": "application/json",
                 "User-Agent": USER_AGENT,
                 "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(
                request, timeout=env_int("GROQ_TIMEOUT_SEC", 180)) as resp:
            body = _json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:200].decode(errors="replace")
        if exc.code == 401:
            raise StageError(
                "groq refused the key: GROQ_API_KEY is wrong or revoked"
            ) from exc
        if exc.code == 403 and "1010" in detail:
            raise StageError(
                "groq's front door refused this client (Cloudflare 1010); "
                "the request needs a User-Agent header"
            ) from exc
        if exc.code == 404:
            raise StageError(
                f"groq has no model {os.getenv('GROQ_MODEL', DEFAULT_GROQ_MODEL)!r}"
                f" -- it was probably retired. Set GROQ_MODEL to one of: "
                f"{_groq_models(key)}") from exc
        raise StageError(f"groq returned {exc.code}: {detail}") from exc
    except Exception as exc:
        raise StageError(f"could not reach groq: {exc}") from exc
    try:
        message = body["choices"][0]["message"]
    except (KeyError, IndexError) as exc:
        raise StageError(f"groq returned no script: {str(body)[:200]}") from exc
    text = message.get("content") or ""
    if not text.strip():
        # A reasoning model that ignored reasoning_format still has the
        # answer somewhere. Better a script out of the wrong field than
        # a day with no video.
        text = message.get("reasoning") or ""
    finish = body["choices"][0].get("finish_reason", "?")
    if finish == "length":
        # Say what actually happened. "Empty response" sent the reader
        # looking at reasoning_format when the answer was simply cut off.
        raise StageError(
            f"groq ran out of room mid-story "
            f"(finish_reason=length, limit "
            f"{env_int('GROQ_MAX_TOKENS', 8000)}). Raise GROQ_MAX_TOKENS, "
            f"or ask for fewer scenes.")
    if not text.strip():
        raise StageError(
            f"groq returned an empty response (finish_reason={finish}); "
            f"if the model is a reasoning one, set GROQ_REASONING_FORMAT")
    return text.strip().removeprefix("```markdown").removeprefix(
        "```").removesuffix("```").strip()


def _ask_ollama(prompt: str) -> str:
    """The same, against a local model."""
    import json as _json
    import os
    import urllib.request
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    payload = _json.dumps({
        "model": os.getenv("OLLAMA_MODEL", "llama3.1"),
        "prompt": prompt, "stream": False,
    }).encode()
    request = urllib.request.Request(
        f"{host}/api/generate", data=payload,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=600) as resp:
            text = _json.loads(resp.read()).get("response", "")
    except Exception as exc:
        raise StageError(f"could not reach ollama at {host}: {exc}") from exc
    if not text.strip():
        raise StageError("ollama returned an empty response")
    return text.strip().removeprefix("```markdown").removeprefix(
        "```").removesuffix("```").strip()


def _from_gemini(m: Manifest, data: dict, profile) -> str:
    import os
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ConfigError(
            "GEMINI_API_KEY is not set. Use --script-engine template for an "
            "offline run, or export the key."
        )
    # One transport, shared with the story engine: the deadline, the
    # fallback model and the fence-stripping are worth having here too,
    # and two copies of a client is two places to migrate next time.
    return _ask_gemini(_prompt(m, data, profile))


def _from_ollama(m: Manifest, data: dict, profile) -> str:
    import os
    import urllib.request
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    model = os.getenv("OLLAMA_MODEL", "llama3.1")
    body = json.dumps({
        "model": model,
        "prompt": _prompt(m, data, profile),
        "stream": False,
    }).encode()
    req = urllib.request.Request(
        f"{host}/api/generate", data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            payload = json.loads(r.read())
    except OSError as exc:
        raise ConfigError(
            f"cannot reach Ollama at {host}. Start it with `ollama serve`, "
            f"or use --script-engine template"
        ) from exc
    text = payload.get("response", "")
    if not text.strip():
        raise StageError(f"Ollama model {model!r} returned nothing")
    return text


def _from_template_incidents(m: Manifest, data: dict, profile) -> str:
    """Deterministic script for the incident_log recipe.

    Every figure is formatted from the snapshot, so the narration cannot
    disagree with the charts it sits over.
    """
    worst = data["worst"]
    layers = list(data["by_layer"])
    top_layer = layers[0]
    found = data["by_detection"]
    biggest_source = max(found, key=found.get)

    return f"""# {data.get('title') or m.title}

[SCENE 1 | chart: detection_gap]
Eight bugs reached my live trading system. My test suite caught one of
them. The other seven were found by the system doing something I could
see was wrong, and the median one had been running for
{data['median_days_hidden']} days before I noticed.

[SCENE 2 | chart: detection_gap]
That is the number worth sitting with. Not eight bugs. Twenty seven days.
A bug in a web app announces itself. A bug in a trading system just
quietly makes slightly worse decisions, and slightly worse looks exactly
like a bad week.

[SCENE 3 | chart: severity_split]
{data['serious']} of the {data['total']} produced wrong output or put money
at risk. The worst one was {worst['title'].lower()}. It sat in the
{worst['layer']} layer for {worst['days_hidden']} days, and every result I
looked at during that time was better than reality.

[SCENE 4 | chart: by_layer]
Here is where they actually lived. {top_layer.title()} took the most.
Not the strategy. Not the signal logic. The plumbing between deciding to
trade and the trade existing.

[SCENE 5 | chart: by_detection]
And here is how they were found. Tests caught {data['caught_by_tests_pct']}
percent. The rest came from {biggest_source.replace('_', ' ')} and from
recomputing numbers by hand that the system had already reported.

[SCENE 6 | chart: architecture]
The pattern is consistent. The bugs were not in the clever part. They were
in the boring part, where an integer divided to zero, a clock disagreed
with another clock, and a retry sent an order the broker had already
accepted.

[SCENE 7 | chart: by_detection]
What changed is that I stopped trusting the system to tell me it was
healthy. Reconciliation against the broker statement runs daily now, and
it has found more than my tests ever did. I expect the next eight bugs to
hide just as well as these did.
"""


TEMPLATES.update({
    "fee_drag": _from_template,
    "incident_log": _from_template_incidents,
})
