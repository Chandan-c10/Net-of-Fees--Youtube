#!/usr/bin/env python3
"""One-time YouTube OAuth. Produces secrets/youtube_token.json.

Prerequisites, done once in the Google Cloud console:
  1. Create a project
  2. Enable "YouTube Data API v3"
  3. Create an OAuth client ID of type "Desktop app"
  4. Download it as secrets/client_secret.json

Note: until the Google Cloud project passes API audit, uploads are
force-locked to private whatever privacy status is requested. Apply for
the audit early -- it has the longest lead time of anything in setup.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT_SECRET = ROOT / "secrets" / "client_secret.json"
sys.path.insert(0, str(ROOT))

# Scopes are widened by environment variable -- YOUTUBE_PLAYLISTS for the
# playlist write, YOUTUBE_ANALYTICS for read-only figures -- because each
# widening is visible on the consent screen and in the API audit.
#
# That list is imported rather than repeated. This file used to keep its
# own copy, which knew about YOUTUBE_PLAYLISTS and had never heard of
# YOUTUBE_ANALYTICS. So "set YOUTUBE_ANALYTICS=1, then re-authorise" --
# which is what analytics.py tells the operator to do -- ran this flow,
# requested the upload scope alone, and saved a token that could not read
# analytics. Nothing failed, and the grant simply never happened. Two
# lists of scopes is one list too many: whatever the pipeline will ask
# for at call time is what consent has to ask for here.
from pipeline.stages.upload import wanted_scopes


def token_path(channel: str | None) -> Path:
    """Where to save. A channel gets its own file so one install can
    publish to several accounts -- see README, 'Several channels'."""
    if not channel:
        return ROOT / "secrets" / "youtube_token.json"
    return ROOT / "secrets" / f"youtube_token_{channel.lower()}.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", help="authorise a second channel, e.g. "
                                          "--channel trading")
    args = parser.parse_args()
    TOKEN = token_path(args.channel)
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("Install the publishing extras first:\n"
              "  pip install -r requirements-publish.txt", file=sys.stderr)
        return 1

    if not CLIENT_SECRET.exists():
        print(f"No client secret at {CLIENT_SECRET}\n\n{__doc__}", file=sys.stderr)
        return 1

    scopes = wanted_scopes()
    print("Asking Google to grant:")
    for scope in scopes:
        print(f"  {scope}")
    print()
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), scopes)
    creds = flow.run_local_server(port=0)
    TOKEN.parent.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    TOKEN.chmod(0o600)  # the refresh token is precious; keep it off other users
    print(f"\nSaved {TOKEN}")
    # Printed because a token that silently lacks a scope is exactly the
    # failure this file caused: the grant is only real if it is listed.
    print("Scopes granted:")
    for scope in creds.scopes or []:
        print(f"  {scope}")
    if args.channel:
        print(f"Profiles whose channel is {args.channel!r} will use it.")
    print("This file is a credential. It is gitignored. Back it up securely.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
