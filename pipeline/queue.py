"""What to make next.

A channel that runs by itself needs to know what the next episode is
about, and that is the one thing no amount of automation supplies. So
it comes from a list: `stories/QUEUE.md`, one title per line, which a
person adds to whenever they think of something.

That is deliberately the only input the channel needs. Everything else
-- writing, pictures, narration, rendering, posting, tidying up -- runs
without anyone. Running out of titles is the one way it stops, and it
says so loudly rather than quietly making nothing.

A title is taken as done when an episode already carries it, so the
same story is never made twice and the list needs no editing after a
run.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from .config import EPISODES_DIR, ROOT
from .logging_setup import get

QUEUE_FILE = ROOT / "stories" / "QUEUE.md"

# A title only has to survive being matched against another title, so
# the comparison ignores everything that is not a word.
_WORDS = re.compile(r"[a-z0-9]+")


def _key(title: str) -> str:
    return " ".join(_WORDS.findall(title.lower()))


def titles(path: Path | None = None) -> list[str]:
    """Every title in the queue, in order.

    A title is a list item: a line beginning with "- ". Anything else
    is prose, a heading or a comment. That rule exists because the
    first version took every non-comment line, read the instructions at
    the top of the file as four stories, and would cheerfully have made
    a video called "One title per line".
    """
    path = path or QUEUE_FILE
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("- "):
            continue
        title = line[2:].strip()
        if title and not title.startswith("~~"):   # ~~struck through~~
            out.append(title)
    return out


# "- [money] What a 2% fee actually costs you" -- the tag says which
# content experiment the title belongs to, and is not part of the title.
_TAG = re.compile(r"^\[(?P<tag>[a-z0-9_-]{1,16})\]\s*(?P<rest>.+)$", re.I)


def split_variant(title: str) -> tuple[str, str]:
    """A queued line as (variant, title). No tag means no variant."""
    m = _TAG.match(title.strip())
    if not m:
        return "", title.strip()
    return m.group("tag").lower(), m.group("rest").strip()


def variant_of(title: str) -> str:
    return split_variant(title)[0]


def plain(title: str) -> str:
    """The title without its experiment tag, which is what gets said
    out loud, put on the thumbnail and typed into YouTube."""
    return split_variant(title)[1]


def _was_posted(manifest: dict) -> bool:
    """Whether this episode actually went out somewhere."""
    for row in manifest.get("platform_posts") or []:
        if row.get("status") == "posted" or row.get("external_id"):
            return True
    return False


def made(episodes_dir: Path | None = None) -> set[str]:
    """Every title that has actually been published.

    Read from the manifests rather than from a list of what has been
    done, because a list of what has been done is a second place for
    the truth to live and the two will disagree.

    A record is not a video. A draft that got as far as a script and
    stopped used to count here, so one abandoned test episode removed
    "The Jackal and the Drum" from the queue for good: the story was
    never made, never posted, and never offered again. Counting only
    what went out also makes a failed run self-healing -- tomorrow
    picks the same story up and finishes it, instead of stepping over
    it and leaving a hole in the channel.
    """
    episodes_dir = episodes_dir or EPISODES_DIR
    if not episodes_dir.exists():
        return set()
    import json
    done = set()
    for directory in episodes_dir.iterdir():
        manifest = directory / "manifest.json"
        if not manifest.exists():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        title = data.get("title", "")
        if title and _was_posted(data):
            # The published title carries a search suffix; the story's
            # own name is what the queue holds.
            done.add(_key(title.split("|")[0]))
    return done


def remaining(path: Path | None = None,
              episodes_dir: Path | None = None) -> list[str]:
    """Titles not yet made, in order.

    Keyed on the title WITHOUT its experiment tag. The published
    episode is called "What a 2% Fee Takes From 20 Years of Saving";
    the queue line is "[money] What a 2% Fee Takes...". Keyed with the
    tag, the two never match, nothing is ever marked made, and the
    autopilot picks the same story every single run -- publishing it
    again and again while the rest of the queue waits.
    """
    done = made(episodes_dir)
    return [t for t in titles(path) if _key(plain(t)) not in done]


def next_title(path: Path | None = None,
               episodes_dir: Path | None = None) -> str | None:
    """The next story to make, or None when the list is spent."""
    left = remaining(path, episodes_dir)
    return left[0] if left else None


CANDIDATES_FILE = ROOT / "stories" / "CANDIDATES.md"

# "- The Blue Jackal — Panchatantra, scored 86. A jackal who dyes..."
_CANDIDATE = re.compile(
    r"^-\s*(?P<title>[^\u2014|]+?)\s*[\u2014|]\s*(?P<source>[^,]+),"
    r"\s*scored\s*(?P<score>\d{1,3})\b")


def proposed(path: Path | None = None) -> list[tuple[str, str, int]]:
    """Titles the proposer has suggested, best first.

    Read from the candidates file the analytics run writes every day.
    Parsed rather than trusted: a line that is not in the documented
    shape is prose, and prose is not a story.
    """
    path = path or CANDIDATES_FILE
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _CANDIDATE.match(line.strip())
        if m:
            out.append((m.group("title").strip(),
                        m.group("source").strip(),
                        int(m.group("score"))))
    out.sort(key=lambda row: row[2], reverse=True)
    return out


def autofill() -> bool:
    """Whether an empty queue may refill itself from the candidates.

    The queue was a person's job on purpose: a channel that queued its
    own suggestions is closer to the mass-produced output YouTube's
    policy names, and that reasoning still stands for choosing WHAT to
    make.

    It stops being the right trade when the queue reaches zero. On
    2026-12-08 it did, and the channel published nothing for six days
    across eleven failed runs while the proposer wrote a fresh list of
    candidates every single one of those days. A gate that stops the
    channel for a week is not oversight, it is an outage.

    So: a person still chooses from the candidates in the ordinary
    course, and this only runs when the alternative is publishing
    nothing at all. Set QUEUE_AUTOFILL=0 to prefer the outage.
    """
    import os
    return os.getenv("QUEUE_AUTOFILL", "1").strip().lower() not in (
        "0", "false", "no", "off")


def refill(path: Path | None = None, episodes_dir: Path | None = None,
           want: int = 8, log=None) -> list[str]:
    """Top the queue up from the proposer's candidates. Titles added.

    Only ever appends, never reorders or removes: the file is a person's
    working document and a machine that rewrote it would be a machine
    that lost someone's note.
    """
    path = path or QUEUE_FILE
    already = {_key(plain(t)) for t in titles(path)} | made(episodes_dir)
    fresh = [t for t, _src, _score in proposed() if _key(t) not in already]
    if not fresh:
        if log:
            log.warning(
                "the queue is empty and the candidates file offers nothing "
                "new to add; a person has to put titles in stories/QUEUE.md")
        return []
    picked = fresh[:want]
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    block = (f"\n# Added automatically on {stamp}, because the queue was "
             f"empty and\n# the channel would otherwise have published "
             f"nothing. Chosen from the\n# proposer's own candidates, "
             f"best score first.\n"
             + "\n".join(f"- {t}" for t in picked) + "\n")
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n"
                    + block, encoding="utf-8")
    if log:
        log.warning(f"queue was empty; added {len(picked)} title(s) from the "
                    f"candidates: {', '.join(picked)}")
    return picked


def episode_id_for(title: str, episodes_dir: Path | None = None) -> str:
    """A short, stable, filesystem-safe id for a title.

    Derived from the title rather than counted, so the same story asked
    for twice lands on the same episode instead of a second one.
    """
    import hashlib
    slug = "-".join(_WORDS.findall(title.lower())[:4]) or "story"
    digest = hashlib.sha256(_key(title).encode()).hexdigest()[:4]
    return f"{slug[:24]}-{digest}"


DEFAULT_LOW_AT = 10


def low_at() -> int:
    """How few titles left counts as running out.

    The old warning fired at one, which is half a day's notice at two
    videos a day. Looking for the next stories while there is still a
    week of them is the difference between choosing and scrambling.
    """
    import os
    try:
        return max(0, int(os.getenv("QUEUE_LOW_AT", DEFAULT_LOW_AT)))
    except (TypeError, ValueError):
        return DEFAULT_LOW_AT


def report(path: Path | None = None,
           episodes_dir: Path | None = None) -> dict:
    """What is left, for the panel and for the scheduled run."""
    left = remaining(path, episodes_dir)
    all_titles = titles(path)
    log = get(None, "queue")
    if not all_titles:
        log.warning(f"no story queue at {path or QUEUE_FILE}")
    elif not left:
        log.warning("every story in the queue has been made; add more "
                    "titles or the channel stops")
    threshold = low_at()
    return {
        "total": len(all_titles),
        "remaining": len(left),
        "next": left[0] if left else None,
        "upcoming": left[:5],
        "exhausted": bool(all_titles) and not left,
        "low": len(left) <= threshold,
        "low_at": threshold,
        # At two a day. What the number actually means to a reader.
        "days_left": round(len(left) / 2, 1),
    }
