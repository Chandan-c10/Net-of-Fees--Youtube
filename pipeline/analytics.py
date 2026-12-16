"""What happened after the video went out.

The pipeline could write, draw, narrate, render and publish, and then
knew nothing. Thirty-one videos went up with no record of which were
watched, where viewers left, or which stories earned a subscriber. A
channel that cannot see its own results is not a channel, it is a
conveyor belt.

This reads YouTube's own figures for each published episode and stores
them beside the episode's record, so a later question -- which stories
hold attention, which openings lose people -- is answered from measured
data rather than from an opinion about folklore.

Read-only, and opt-in: YOUTUBE_ANALYTICS must be set before authorising,
because a wider scope is a thing the consent screen shows and a person
should choose.
"""

from __future__ import annotations

import datetime as dt
import json

from . import archive
from .errors import ConfigError, StageError
from .logging_setup import get

# What is worth asking for. Deliberately short: a metric nobody reads is
# a column that makes a table harder to read.
METRICS = (
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "likes",
    "comments",
    "shares",
    "subscribersGained",
)

# YouTube has no data for a video published minutes ago, and its figures
# keep moving for days. Asking from the day before publication and up to
# today gives the whole life of the video so far.
EARLIEST = "2020-01-01"


def analytics_key(episode_id: str) -> str:
    """Where an episode's figures live. Under record/, so never expired."""
    return archive.record_key(episode_id, "analytics.json")


def _client(channel: str = "default"):
    """A YouTube Analytics client, or a refusal that says what to do."""
    from .stages.upload import ANALYTICS_SCOPE, _credentials, wanted_scopes

    # Asked fresh rather than read from the module-level SCOPES, which
    # is fixed at import and goes stale the moment a caller changes the
    # environment.
    if ANALYTICS_SCOPE not in wanted_scopes():
        raise ConfigError(
            "analytics is off in this process: YOUTUBE_ANALYTICS is not "
            "set.\n"
            "  Set it, and if the stored token predates the opt-in, "
            "re-authorise too:\n"
            "    YOUTUBE_ANALYTICS=1 python run.py connect --force"
        )
    creds = _credentials(channel)
    # Checked before the client library is even imported, because a
    # grant that was never given is the likelier problem and the one
    # with an actionable message.
    #
    # The environment variable says what to ASK for at consent time. The
    # token says what was GRANTED, and only the token can be believed:
    # the variable was set, the check above passed, and the request
    # failed at Google with a message about scopes that named nothing
    # the operator could fix.
    if ANALYTICS_SCOPE not in (creds.scopes or []):
        raise ConfigError(
            "the stored YouTube token does not carry the analytics scope.\n"
            f"  It has: {', '.join(creds.scopes or ['(none recorded)'])}\n"
            "  Re-authorise, which opens a browser and needs the variable "
            "set for the flow itself:\n"
            "    YOUTUBE_ANALYTICS=1 python run.py connect --force\n"
            "  Then copy secrets/youtube_token.json into the "
            "YOUTUBE_TOKEN_JSON secret, or the cloud keeps the old one."
        )
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise ConfigError(
            "YouTube libraries are not installed.\n"
            "  pip install google-api-python-client google-auth-oauthlib"
        ) from exc
    return build("youtubeAnalytics", "v2", credentials=creds,
                 cache_discovery=False)


def for_video(client, video_id: str, since: str = EARLIEST,
              until: str | None = None) -> dict:
    """One video's figures, as a plain dict of metric to number.

    Raises rather than returning zeros when the request fails: a row of
    zeros is indistinguishable from a video nobody watched, and the
    difference matters.
    """
    until = until or dt.date.today().isoformat()
    try:
        response = client.reports().query(
            ids="channel==MINE", startDate=since, endDate=until,
            metrics=",".join(METRICS), filters=f"video=={video_id}",
        ).execute()
    except Exception as exc:
        raise StageError(f"analytics for {video_id}: {exc}") from exc

    rows = response.get("rows") or []
    names = [c["name"] for c in response.get("columnHeaders", [])]
    if not rows:
        # A video published today, or one with too few views to report.
        return dict.fromkeys(METRICS, 0) | {"measured": False}
    return dict(zip(names, rows[0], strict=False)) | {"measured": True}


def published_episodes(target: archive.Target | None = None) -> list[dict]:
    """Every episode that actually went out, with its video id."""
    target = target or archive.Target()
    out = []
    rows = archive._list_objects(target)
    for eid in sorted({k.split("/")[1] for k, _s, _m in rows
                       if k.startswith("record/")}):
        try:
            raw = archive.read_object(
                archive.record_key(eid, "manifest.json"), target)
            m = json.loads(raw)
        except Exception:
            continue
        for row in m.get("platform_posts") or []:
            if row.get("platform") == "youtube" and row.get("external_id"):
                out.append({
                    "id": eid,
                    "video_id": row["external_id"],
                    "title": m.get("title", ""),
                    "posted_at": row.get("posted_at", ""),
                    "scenes": len(m.get("scenes", [])),
                    # Which content experiment this was. Without it the
                    # figures can be grouped by date and by nothing
                    # else, which is why six weeks of videos could not
                    # answer "which kind works".
                    "variant": m.get("variant", "") or "fable",
                    "written_by": (m.get("stages", {}).get("script", {})
                                   .get("data", {}).get("written_by", "")),
                })
                break
    return out


def collect(channel: str = "default", target: archive.Target | None = None,
            log=None) -> dict:
    """Fetch every published episode's figures and store them.

    Stored one object per episode rather than one big table, because a
    table has to be rewritten whole and an object does not -- and a
    failed run should cost the episodes it did not reach, not the ones
    it already had.
    """
    log = log or get(None, "analytics")
    target = target or archive.Target()
    if not target.configured:
        raise ConfigError("archive storage is not configured: "
                          + ", ".join(target.missing()) + " not set")

    client = _client(channel)
    episodes = published_episodes(target)
    measured, empty, failed = [], [], {}
    for ep in episodes:
        try:
            figures = for_video(client, ep["video_id"])
        except StageError as exc:
            failed[ep["id"]] = str(exc)[:160]
            log.warning(f"{ep['id']}: {exc}")
            continue
        record = ep | {"fetched_at": dt.datetime.now(dt.UTC).isoformat(),
                       "metrics": figures}
        archive.put_bytes(json.dumps(record, indent=2).encode("utf-8"),
                          analytics_key(ep["id"]), target, "application/json")
        (measured if figures.get("measured") else empty).append(ep["id"])

    log.info(f"{len(measured)} measured, {len(empty)} with no data yet, "
             f"{len(failed)} failed")
    return {"measured": measured, "no_data": empty, "failed": failed,
            "episodes": len(episodes)}


def by_variant(rows: list[dict] | None = None) -> list[dict]:
    """The figures grouped by the kind of video, best-watched first.

    The experiment's whole purpose. A mean over a handful of videos is
    weak evidence, so the count comes back with it and the caller is
    expected to say so out loud rather than quietly rank four numbers
    that are each one viewer wide.
    """
    rows = table() if rows is None else rows
    buckets: dict[str, list[dict]] = {}
    for row in rows:
        buckets.setdefault(row.get("variant") or "fable", []).append(row)
    out = []
    for name, group in buckets.items():
        watched = [(r.get("metrics") or {}).get("averageViewPercentage") or 0
                   for r in group]
        views = [(r.get("metrics") or {}).get("views") or 0 for r in group]
        subs = [(r.get("metrics") or {}).get("subscribersGained") or 0
                for r in group]
        out.append({
            "variant": name,
            "videos": len(group),
            "views": sum(views),
            "views_each": round(sum(views) / len(group), 1),
            "watched_pct": round(sum(watched) / len(group), 1),
            "best_pct": round(max(watched), 1) if watched else 0,
            "subscribers": sum(subs),
        })
    out.sort(key=lambda r: r["watched_pct"], reverse=True)
    return out


def verdict(groups: list[dict], floor: int = 5) -> str:
    """What the experiment is entitled to conclude, which is usually
    less than it looks like."""
    if not groups:
        return "nothing measured yet."
    thin = [g["variant"] for g in groups if g["videos"] < floor]
    best, *rest = groups
    line = (f"best so far: {best['variant']} at {best['watched_pct']}% "
            f"watched over {best['videos']} video(s)")
    if thin:
        line += (f"\n  TOO EARLY TO CALL: {', '.join(thin)} have fewer than "
                 f"{floor} videos each. At a few views apiece a single "
                 f"viewer moves the average, so do not pick a winner yet.")
    elif rest and best["watched_pct"] - rest[0]["watched_pct"] < 10:
        line += (f"\n  but {rest[0]['variant']} is within 10 points, which "
                 f"is inside the noise at these view counts.")
    return line


def table(target: archive.Target | None = None) -> list[dict]:
    """Everything collected so far, best-watched first.

    Sorted by how much of the video people actually watched rather than
    by views: views measure what the platform showed, percentage watched
    measures what the story earned.
    """
    target = target or archive.Target()
    rows = []
    for key, _size, _mod in archive._list_objects(target):
        if not key.endswith("/analytics.json"):
            continue
        try:
            rows.append(json.loads(archive.read_object(key, target)))
        except Exception:
            continue
    rows.sort(key=lambda r: r.get("metrics", {}).get("averageViewPercentage",
                                                     0) or 0, reverse=True)
    return rows
