"""What YouTube would rather this channel did not say.

Two different problems wear the same coat, and they need different
answers.

The first is language that makes a video ineligible for advertising or
gets it age-restricted: profanity, slurs, sexual content, hate. A model
writing folk tales is unlikely to produce it, so this is a backstop
rather than a daily concern -- but a backstop with nothing behind it is
how an unattended channel gets a strike.

The second is the one that actually happens here. The Panchatantra and
the Jataka are not gentle: animals are eaten, tricked to their deaths
and crushed. A published episode already ends with a tortoise who
"crashed against the sharp stones and perished at once", and the
channel is tagged for children. YouTube's made-for-kids rules treat
graphic harm differently from the rest of the platform, and a wholesome
retelling is also simply a better children's video.

So: blocked words stop an episode. Harsh ones ask the writer for a
gentler telling, which is free, because the script stage already knows
how to ask again.
"""

from __future__ import annotations

import os
import re

from .config import ROOT

# Extra terms, one per line, '#' for a comment. Kept in a file rather
# than in code so the list can grow without a commit, and so nothing
# here has to spell out a slur to refuse one.
EXTRA_BLOCKED = ROOT / "data" / "blocked_words.txt"

# Representative, not exhaustive -- the file above is how it is extended.
# Ineligible for advertising, or age-restricting, whatever the context.
BLOCKED = (
    "fuck", "shit", "bitch", "bastard", "asshole", "whore", "slut",
    "rape", "porn", "sex", "nude", "naked",
    "suicide", "kill yourself", "self-harm",
    "cocaine", "heroin", "meth",
)

# Fine on the platform, wrong for a children's story told in pictures.
# The writer is asked for a gentler telling; the episode is not stopped.
HARSH = (
    "perished", "perish", "corpse", "blood", "bleeding", "bloody",
    "slaughter", "slaughtered", "butchered", "devoured", "strangled",
    "drowned", "burned alive", "torn apart", "ripped apart",
    "stabbed", "crushed to death", "beaten to death", "starved to death",
)


def _file_terms() -> tuple[str, ...]:
    try:
        lines = EXTRA_BLOCKED.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    return tuple(ln.strip().lower() for ln in lines
                 if ln.strip() and not ln.startswith("#"))


def blocked_terms() -> tuple[str, ...]:
    return BLOCKED + _file_terms()


def _found(text: str, terms) -> list[str]:
    """Which terms appear, matched on word boundaries.

    Boundaries matter: "class" contains an insult, "grass" contains
    another, and a filter that fires on those is a filter somebody
    turns off.
    """
    low = text.lower()
    hits = []
    for term in terms:
        pattern = r"\b" + re.escape(term).replace(r"\ ", r"\s+") + r"\b"
        if re.search(pattern, low):
            hits.append(term)
    return hits


def for_children(profile) -> bool:
    """Whether this profile's audience makes harsh wording a problem."""
    declared = getattr(profile, "AUDIENCE", None)
    if declared:
        return str(declared).lower() in ("kids", "children", "family")
    # The hashtags say who it is for when nothing else does.
    tags = " ".join(getattr(profile, "HASHTAGS", ()) or ()).lower()
    return "kids" in tags or "bedtime" in tags


# How hard the filter holds. One setting, because the question people
# actually ask is "does this stop a video or not".
GATES = ("block", "warn", "off")
DEFAULT_GATE = "block"


def gate() -> str:
    """Whether bad language stops an episode, warns, or is ignored.

    block  blocked words stop the episode; harsh wording is asked about
           once and then allowed through.
    warn   nothing is stopped. Both are asked about once and logged.
    off    nothing is checked.

    An unrecognised value falls back to `block` rather than to `off`: a
    typo in a setting should not quietly remove a guard.
    """
    raw = os.getenv("CONTENT_GATE", "").strip().lower()
    if raw in GATES:
        return raw
    # Kept working: CONTENT_FILTER=0 was the original off switch.
    if os.getenv("CONTENT_FILTER", "1").strip().lower() in (
            "0", "false", "no", "off"):
        return "off"
    return DEFAULT_GATE


def enabled() -> bool:
    return gate() != "off"


def stops_an_episode() -> bool:
    """Whether a blocked word is fatal, or only worth saying."""
    return gate() == "block"


def inspect(text: str, profile=None) -> dict:
    """What is wrong with this narration, if anything."""
    if not enabled():
        return {"blocked": [], "harsh": [], "checked": False}
    return {
        "blocked": _found(text, blocked_terms()),
        "harsh": _found(text, HARSH) if for_children(profile) else [],
        "checked": True,
    }


def complaint(found: dict) -> str:
    """One line a writer can act on, or empty when there is nothing."""
    if found.get("blocked"):
        return (
            f"the narration uses language that would make this video "
            f"ineligible for advertising or age-restricted: "
            f"{', '.join(sorted(set(found['blocked'])))}. Retell it "
            f"without those words."
        )
    if found.get("harsh"):
        return (
            f"this is a children's channel and the narration is graphic: "
            f"{', '.join(sorted(set(found['harsh'])))}. Tell the same "
            f"story without dwelling on injury or death -- a character "
            f"may be defeated, hurt or never seen again without the "
            f"words describing what that looked like."
        )
    return ""
