"""Stories worth considering next, proposed rather than produced.

The queue is the one thing the channel needs from a person, and filling
it by hand is the one chore automation never took. This closes that --
but it proposes into a separate file, never into the queue itself.

That boundary is deliberate and it is the same one `trends` draws.
YouTube's inauthentic-content policy names mass-produced, repetitive
output built from templates. A system that read a trend and queued
fifteen videos would be describing itself. So a candidate is a
suggestion with its evidence attached, and a person moves it across.

What makes the suggestions worth reading is the measurement: proposals
lean on the stories that actually held attention, which is knowable
only because the analytics job records it.
"""

from __future__ import annotations

import datetime as dt
import re

from .config import ROOT
from .logging_setup import get

CANDIDATES_FILE = ROOT / "stories" / "CANDIDATES.md"

# Enough to choose from, few enough to read in one sitting.
DEFAULT_WANTED = 12


def already_known(queue_titles: list[str], published: set[str]) -> set[str]:
    """Every title not worth proposing again."""
    from .queue import _key
    return {_key(t) for t in queue_titles} | published


def _evidence(topics: list) -> str:
    """What the trend report actually found, for the prompt and the file."""
    lines = []
    for topic in topics[:8]:
        label = getattr(topic, "label", None) or getattr(topic, "term", "")
        count = len(getattr(topic, "signals", []) or [])
        if label:
            lines.append(f"- {label} ({count} signal(s))")
    return "\n".join(lines) or "- (no trend signals found)"


def _performance(rows: list[dict], best: int = 5) -> str:
    """What has held attention so far, as plain lines for the prompt."""
    measured = [r for r in rows if r.get("metrics", {}).get("measured")]
    if len(measured) < 3:
        return "(not enough measured videos yet to say what works)"
    out = []
    for row in measured[:best]:
        met = row["metrics"]
        out.append(f"- {row.get('title', '')[:60]} — "
                   f"{met.get('averageViewPercentage', 0):.0f}% watched, "
                   f"{row.get('scenes', 0)} scenes")
    return "\n".join(out)


def prompt_for(source: str, topics: list, performance: list[dict],
               avoid: set[str], wanted: int = DEFAULT_WANTED) -> str:
    """What to ask the writer for."""
    # A section that says "(no trend signals found)" is worse than no
    # section: it asks the model to prefer stories touching something
    # that is not there. This channel retells a fixed public-domain
    # corpus, so trends are a bonus, never the basis.
    discussed = (f"""
WHAT IS CURRENTLY BEING DISCUSSED (from trending sources):
{_evidence(topics)}
""" if topics else "")

    return f"""Propose {wanted} stories for a short-video channel that
retells {source} and other public-domain folk tales.
{discussed}
WHAT HAS ACTUALLY HELD ATTENTION ON THIS CHANNEL:
{_performance(performance)}

RULES
- Every story must be genuinely public domain: {source}, Jataka, Aesop,
  Hitopadesha or a comparable collection. Name the collection.
- Do not invent a tale. If you are not certain a story exists in that
  collection, leave it out.
- Do not propose any of these, which are made or queued already:
  {', '.join(sorted(avoid)) or '(none)'}
- Prefer stories close in kind to the ones that held attention above.
  A weak link to a trending subject is worse than no link at all.
- Score each out of 100: curiosity 30, how well it can be shown in
  pictures 30, how close it sits to what has held attention here 25,
  how little it repeats what is already made 15.

FORMAT, one per line, nothing else:
- <Title> | <collection> | <score> | <one sentence on why>
"""


# Liberal on purpose. The first version required a leading "- " and all
# four fields, and on 2026-12-01 it turned a real answer into zero rows
# without saying so -- the file read "(the writer returned nothing
# usable)" and nobody could tell whether the model had failed or the
# regex had. A bullet may be "-", "*" or "1.", the score may be missing,
# and the reason may be absent; only a title and a collection are
# required, because those are the two things a person needs in order to
# choose.
LINE = re.compile(
    r"^(?:[-*\u2022]|\d{1,2}[.)])?\s*(?P<title>[^|]+?)\s*\|"
    r"\s*(?P<source>[^|]+?)\s*"
    r"(?:\|\s*(?P<score>\d{1,3})\s*)?"
    r"(?:\|\s*(?P<why>.*))?$")


def parse(text: str) -> list[dict]:
    """The model's answer, as rows. Anything malformed is dropped."""
    out = []
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if not m:
            continue
        title = m.group("title").strip().strip("*_`")
        collection = m.group("source").strip()
        # A header row the model echoed, or a markdown table rule.
        if not title or set(title) <= set("-| ") or title.lower() in (
                "title", "story", "name"):
            continue
        raw_score = m.group("score")
        out.append({
            "title": title,
            "source": collection,
            # No score is not a reason to drop a usable suggestion; it
            # sorts in the middle until a person reads it.
            "score": min(100, max(0, int(raw_score))) if raw_score else 50,
            "why": (m.group("why") or "").strip(),
        })
    out.sort(key=lambda r: r["score"], reverse=True)
    return out


def render(rows: list[dict], topics: list, when: str | None = None) -> str:
    """The candidates file, written for a person to read and choose from."""
    when = when or dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    body = [
        "# Story candidates",
        "",
        f"Proposed {when}. Nothing here is queued.",
        "",
        "Move a line you want into `stories/QUEUE.md`, as a `- Title`",
        "list item. That is the only way a story gets made, and it is",
        "deliberate: a channel that queued its own suggestions would be",
        "the mass-produced output YouTube's policy names.",
        "",
        "## What was being discussed",
        "",
        _evidence(topics),
        "",
        "## Candidates",
        "",
    ]
    for row in rows:
        body.append(f"- {row['title']} — {row['source']}, "
                    f"scored {row['score']}. {row['why']}")
    if not rows:
        body.append("- (the writer returned nothing usable)")
    return "\n".join(body) + "\n"


def niche_report(performance: list[dict], topics: list) -> str:
    """Which kinds of story are working, from measured retention.

    Written as prose for a mail rather than a score table, because the
    answer a person wants is "what should I make more of", and a table
    of weights is not that.

    Says plainly when there is not enough measured data, rather than
    ranking three videos and calling it a niche. The playbook this came
    from awards points for "audience interest evidence"; with no
    evidence that is a number invented to look like one.
    """
    measured = [r for r in performance if r.get("metrics", {}).get("measured")]
    if len(measured) < 8:
        return (
            f"Only {len(measured)} videos have measured figures, which is "
            f"too few to name a niche. Collect for a fortnight before "
            f"reading anything into the ranking: at two a day that is "
            f"about twenty-eight videos, enough for the difference "
            f"between two kinds of story to mean something."
        )

    def watched(row):
        return row["metrics"].get("averageViewPercentage", 0) or 0

    best, worst = measured[:5], measured[-5:]
    gap = (sum(map(watched, best)) / len(best)
           - sum(map(watched, worst)) / len(worst))
    lines = [
        f"{len(measured)} videos measured. The best five hold "
        f"{sum(map(watched, best)) / len(best):.0f}% of the video, the "
        f"worst five {sum(map(watched, worst)) / len(worst):.0f}% -- a "
        f"{gap:.0f} point spread.",
        "",
        "Holding attention:",
    ]
    lines += [f"  {watched(r):5.1f}%  {r.get('title', '')[:52]}" for r in best]
    lines += ["", "Losing people:"]
    lines += [f"  {watched(r):5.1f}%  {r.get('title', '')[:52]}" for r in worst]

    scenes_best = [r.get("scenes", 0) for r in best if r.get("scenes")]
    scenes_worst = [r.get("scenes", 0) for r in worst if r.get("scenes")]
    if scenes_best and scenes_worst:
        lines += ["", f"Length: the best average "
                      f"{sum(scenes_best) / len(scenes_best):.0f} scenes, "
                      f"the worst {sum(scenes_worst) / len(scenes_worst):.0f}."]
    if gap < 10:
        lines += ["", "The spread is narrow, so the differences here are "
                       "probably noise rather than a signal about subject."]
    if topics:
        lines += ["", "Currently discussed, for the next batch:",
                  _evidence(topics)]
    return "\n".join(lines)


def propose(profile, wanted: int = DEFAULT_WANTED, write: bool = True,
            log=None) -> dict:
    """Find trends, read what worked, ask for candidates, write the file."""
    from . import analytics, queue, trends
    from .stages.script_gen import write_with_any_model

    log = log or get(None, "candidates")
    source = getattr(profile, "STORY_SOURCE", "Panchatantra")

    try:
        report = trends.research(trends.default_sources(profile),
                                 trends.keywords_for(profile))
        topics = report.get("topics", []) if isinstance(report, dict) else []
    except Exception as exc:
        log.warning(f"no trend signals: {exc}")
        topics = []

    try:
        performance = analytics.table()
    except Exception as exc:
        log.warning(f"no performance data: {exc}")
        performance = []

    published = {queue._key(r.get("title", "").split("|")[0])
                 for r in performance}
    avoid = already_known(queue.titles(), published)

    text = write_with_any_model(
        prompt_for(source, topics, performance, avoid, wanted))
    rows = parse(text)

    # The prompt lists what is already made or queued and says not to
    # propose it. On 2026-12-02 the model's highest-scored suggestion,
    # at 86, was The Monkey and the Crocodile -- already published, 9
    # views, 28% watched. An instruction is not a guarantee, so the
    # list is enforced here rather than asked for. Dropping a row is
    # right even though it shortens the answer: a suggestion someone
    # has to recognise as already made is worse than no suggestion.
    kept, repeats = [], []
    for row in rows:
        if queue._key(row["title"]) in avoid:
            repeats.append(row["title"])
        else:
            kept.append(row)
    if repeats:
        log.warning(
            f"dropped {len(repeats)} suggestion(s) already made or queued, "
            f"which the prompt had asked it to avoid: {', '.join(repeats)}")
    rows = kept

    log.info(f"{len(rows)} candidates from {len(topics)} trend topic(s) "
             f"and {len(performance)} measured video(s)")
    if not rows:
        # Without this the failure is undiagnosable: the file says the
        # writer returned nothing usable and there is no way to tell
        # whether the model answered badly or the parser rejected a good
        # answer. It cost a day of looking in the wrong place.
        head = " / ".join(line.strip() for line in text.splitlines()
                          if line.strip())[:400]
        log.warning(
            f"nothing parsed from {len(text)} characters of answer. "
            f"It began: {head or '(empty)'}")

    if write:
        CANDIDATES_FILE.parent.mkdir(parents=True, exist_ok=True)
        CANDIDATES_FILE.write_text(render(rows, topics), encoding="utf-8")
    return {"candidates": rows, "topics": len(topics),
            "measured": len(performance), "path": str(CANDIDATES_FILE),
            "niche": niche_report(performance, topics)}
