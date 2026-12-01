"""The script.md format: the contract between script_gen and every stage after it.

A scene header looks like:

    [SCENE 1 | chart: fee_stack | voice: chandan_en]

`chart` names a visual spec key the profile must implement. `voice`
overrides the episode default. Both are optional; a scene with no chart
renders the profile's title card.

A scene may also carry one picture directive, on its own line inside the
scene:

    [SCENE 3]

    IMAGE: a man in his fifties on a village doorstep at dusk, head
    lowered, exhausted; medium shot

    He had not told anyone about the debt.

It sits in the body rather than the header because a usable prompt is a
sentence with commas and semicolons in it, and the header is a
pipe-and-colon list that cannot hold one.

The directive is removed from the narration. That is the whole reason it
is parsed here rather than left for a later stage to strip: a line that
reaches the voice engine gets read aloud, and "IMAGE: a man in his
fifties" in the middle of a story is unrecoverable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import ValidationError
from .manifest import Scene

HEADER = re.compile(r"^\[SCENE\s+(\d+)\s*(?:\|(?P<attrs>[^\]]*))?\]\s*$", re.IGNORECASE)
_ATTR = re.compile(r"(?P<key>[a-z_]+)\s*:\s*(?P<value>[^|]+)", re.IGNORECASE)

KNOWN_ATTRS = frozenset({"chart", "voice", "type", "annotate"})

# Matched case-insensitively, and only at the start of a line, so a
# sentence that happens to contain the word image is still narration.
IMAGE_LINE = re.compile(r"^\s*IMAGE\s*:\s*(?P<prompt>.+?)\s*$", re.IGNORECASE)

# "IMAGE: same" keeps the previous scene's picture, and the camera moves
# across it instead. A story that stays in one room for ten seconds
# should look like one room for ten seconds; cutting to a new picture
# because the narration moved on is what makes a video read as a
# slideshow with words over it.
#
# Recognised here rather than in the image stage so the rule has one
# home: the parser, the script checks and the renderer all ask the same
# question of the same string.
HOLD_WORDS = frozenset({
    "same", "same as above", "same as before", "continue", "continues",
    "hold", "unchanged", "no change",
})


# A model told to "write IMAGE: same" writes it in full, after the label
# it was already given: "IMAGE: IMAGE: same". The prompt then reads
# "IMAGE: same", which is not a hold word, so the scene kept its own
# picture and a provider was asked to draw the literal string. Seen in a
# real story on 2026-12-01, in six scenes out of twenty-two. The
# contract no longer invites it; this makes the parser proof against it,
# because the next model will echo some label somewhere.
_ECHOED_LABEL = re.compile(r"^\s*IMAGE\s*:\s*", re.IGNORECASE)


def strip_echoed_label(prompt: str | None) -> str:
    """Drop IMAGE: labels a model repeated inside its own value.

    Only a label with its colon is removed, so a prompt that opens
    "Image of a lion at dusk" is left exactly as written.
    """
    out = prompt or ""
    while True:
        trimmed = _ECHOED_LABEL.sub("", out, count=1)
        if trimmed == out:
            return out.strip()
        out = trimmed


def is_hold(prompt: str | None) -> bool:
    """Whether this scene keeps the picture the last one used."""
    cleaned = strip_echoed_label(prompt)
    return cleaned.strip().strip(".").lower() in HOLD_WORDS


@dataclass
class ParsedScene:
    index: int
    text: str
    attrs: dict[str, str]
    image: str = ""


def parse_attrs(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    attrs: dict[str, str] = {}
    for m in _ATTR.finditer(raw):
        key = m.group("key").strip().lower()
        value = m.group("value").strip()
        if key not in KNOWN_ATTRS:
            raise ValidationError(
                f"unknown scene attribute {key!r}; known: {sorted(KNOWN_ATTRS)}"
            )
        attrs[key] = value
    return attrs


def parse(text: str) -> list[ParsedScene]:
    """Split a script into scenes. Raises on anything ambiguous."""
    scenes: list[ParsedScene] = []
    current: ParsedScene | None = None
    body: list[str] = []
    preamble: list[str] = []

    for lineno, line in enumerate(text.splitlines(), start=1):
        m = HEADER.match(line.strip())
        if m:
            if current is not None:
                current.text = "\n".join(body).strip()
                scenes.append(current)
            try:
                attrs = parse_attrs(m.group("attrs"))
            except ValidationError as exc:
                raise ValidationError(f"line {lineno}: {exc}") from exc
            current = ParsedScene(index=int(m.group(1)), text="", attrs=attrs)
            body = []
        elif current is None:
            if line.strip():
                preamble.append(line)
        else:
            picture = IMAGE_LINE.match(line)
            if picture:
                if current.image:
                    raise ValidationError(
                        f"line {lineno}: scene {current.index} has two IMAGE "
                        "lines. One scene is one picture; split the scene."
                    )
                current.image = strip_echoed_label(picture.group("prompt"))
                continue
            body.append(line)

    if current is not None:
        current.text = "\n".join(body).strip()
        scenes.append(current)

    if not scenes:
        raise ValidationError(
            "script contains no [SCENE n] headers. "
            "Every narrated line must sit under a scene header."
        )

    indices = [s.index for s in scenes]
    if indices != sorted(indices):
        raise ValidationError(f"scene headers are out of order: {indices}")
    if len(indices) != len(set(indices)):
        dupes = [i for i in indices if indices.count(i) > 1]
        raise ValidationError(f"duplicate scene numbers: {sorted(set(dupes))}")
    if indices != list(range(1, len(indices) + 1)):
        raise ValidationError(
            f"scene numbers must run 1..{len(indices)} with no gaps, got {indices}"
        )
    for s in scenes:
        if not s.text.strip():
            raise ValidationError(f"scene {s.index} has no narration text")

    return scenes


def drop_silent_scenes(text: str) -> tuple[str, list[int]]:
    """Remove scenes a model left with a picture and no words.

    `parse` is strict on purpose: a script a person wrote with an empty
    scene is a mistake they want told about. A generated one is
    different -- a model occasionally emits a header and an IMAGE line
    and forgets the narration, which costs a whole slot because scene
    numbers must run 1..n with no gaps, so the episode cannot even be
    repaired by deleting the scene.

    A scene with no narration has no duration: nothing is said over it,
    so nothing can be shown. Dropping it loses a picture, not a line of
    the story. The survivors are renumbered, and the dropped numbers
    are returned so the caller can say what happened.
    """
    blocks: list[tuple[str, list[str]]] = []
    header: str | None = None
    body: list[str] = []
    preamble: list[str] = []
    for line in text.splitlines():
        if HEADER.match(line.strip()):
            if header is not None:
                blocks.append((header, body))
            header, body = line, []
        elif header is None:
            preamble.append(line)
        else:
            body.append(line)
    if header is not None:
        blocks.append((header, body))

    kept, dropped = [], []
    for head, lines in blocks:
        spoken = [ln for ln in lines
                  if ln.strip() and not IMAGE_LINE.match(ln)]
        if spoken:
            kept.append((head, lines))
        else:
            m = HEADER.match(head.strip())
            dropped.append(int(m.group(1)) if m else 0)

    if not dropped:
        return text, []

    out = list(preamble)
    for number, (head, lines) in enumerate(kept, start=1):
        m = HEADER.match(head.strip())
        attrs = m.group("attrs") if m else None
        out.append(f"[SCENE {number}" + (f" |{attrs}]" if attrs else "]"))
        out.extend(lines)
    return "\n".join(out), dropped


def to_scenes(parsed: list[ParsedScene], default_voice: str | None = None) -> list[Scene]:
    out: list[Scene] = []
    for p in parsed:
        spec: dict[str, object] = {}
        if "chart" in p.attrs:
            spec["data_key"] = p.attrs["chart"]
        if "type" in p.attrs:
            spec["type"] = p.attrs["type"]
        if "annotate" in p.attrs:
            spec["annotate"] = [a.strip() for a in p.attrs["annotate"].split(",")]
        out.append(
            Scene(
                index=p.index,
                text=p.text,
                visual_spec=spec,
                image_prompt=p.image,
                voice=p.attrs.get("voice", default_voice),
            )
        )
    return out


def render(scenes: list[Scene], title: str) -> str:
    """Write scenes back out as script.md, so a round trip is lossless."""
    lines = [f"# {title}", ""]
    for s in scenes:
        attrs = []
        if s.visual_spec.get("data_key"):
            attrs.append(f"chart: {s.visual_spec['data_key']}")
        if s.visual_spec.get("type"):
            attrs.append(f"type: {s.visual_spec['type']}")
        if s.visual_spec.get("annotate"):
            attrs.append("annotate: " + ", ".join(s.visual_spec["annotate"]))
        if s.voice:
            attrs.append(f"voice: {s.voice}")
        header = f"[SCENE {s.index}"
        if attrs:
            header += " | " + " | ".join(attrs)
        header += "]"
        lines += [header, ""]
        if s.image_prompt:
            lines += [f"IMAGE: {s.image_prompt}", ""]
        lines += [s.text, ""]
    return "\n".join(lines).rstrip() + "\n"


def validate_against_snapshot(scenes: list[Scene], snapshot: dict,
                              profile=None) -> None:
    """Every data_key a scene references must resolve to something renderable.

    A key is valid if it is either a field in the snapshot or a chart the
    profile implements. This is the check that catches a scene the model
    invented, and it runs at Gate 1 before any render -- architecture doc,
    section 21.

    The profile is asked what it can draw rather than the list being
    hardcoded here, so adding a chart to a profile needs no change to this
    module.
    """
    # A picture profile does not derive its frame from the data, so a
    # scene's data_key carries no promise it has to keep. Asking the
    # profile is the point of this check; a profile that binds nothing
    # says so rather than being special-cased here.
    if profile is not None and not getattr(
            profile.visuals, "binds_data_keys", lambda: True)():
        return

    renderable: set[str] = set()
    if profile is not None:
        try:
            renderable = set(profile.visuals.available_keys())
        except AttributeError:
            renderable = set()

    missing: list[str] = []
    for s in scenes:
        key = s.visual_spec.get("data_key")
        if key and key not in snapshot and key not in renderable:
            missing.append(f"scene {s.index} -> {key!r}")

    if missing:
        where = "the snapshot"
        if renderable:
            where += f" or the {getattr(profile, 'PROFILE_NAME', '?')!r} profile"
        raise ValidationError(
            f"scenes reference data keys absent from {where}: "
            + "; ".join(missing)
            + f"\n  snapshot keys: {sorted(snapshot)}"
            + (f"\n  profile charts: {sorted(renderable)}" if renderable else "")
        )
