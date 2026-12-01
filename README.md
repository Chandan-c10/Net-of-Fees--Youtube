# Net of Fees — a channel that runs itself

Publishes a narrated, illustrated story to YouTube twice a day without
anyone present. It takes a title from a list, writes the story, draws a
picture for every scene, narrates it, renders a vertical video, uploads
it, backs it up, and then measures what happened.

It runs on GitHub's machines and stores in Cloudflare R2. **Your laptop
is not involved.** It can be shut.

The name is historical: this began as a channel about trading costs. It
now tells Panchatantra and Jataka fables, which is a change of profile,
not of machinery.

---

## The daily loop

```
stories/QUEUE.md          one title per line — the only thing it needs from you
   ↓
autopilot (twice a day)   write → draw → narrate → render → publish → back up
   ↓
analytics (every night)   read YouTube's figures, propose what to make next
```

| What runs | When | What it does |
|---|---|---|
| `autopilot` | twice daily | makes and publishes one story (~90 seconds, ~20 scenes) |
| `cleanup` | nightly | expires what is past its retention |
| `analytics` | nightly | collects figures, writes fresh story candidates |
| `analytics` | Mondays | mails you the five best and five worst |

**The channel is aimed at the United States.** `CHANNEL_TZ` is
`America/New_York` and the publishing slots are **noon and 7pm
Eastern** — inside the windows the published studies name for short
video. That is provisional: YouTube will say exactly when this
audience is watching once the analytics scope is granted, and that
answer beats any study of somebody else's channel.

**When a runner starts is not when a video appears.** GitHub runs
free-tier schedules five to ten hours late. The upload carries its
release time, so **YouTube publishes it at the exact minute**, whether
or not anything of ours is running. Set `YOUTUBE_SCHEDULE=0` to go back
to publishing the moment a run finishes.

---

## What you actually have to do

**Keep titles in `stories/QUEUE.md`.** That is the whole job. Running
out is the one way the channel stops, and it mails you when one title is
left.

Everything else is automatic, including choosing what to make next:
`stories/CANDIDATES.md` is rewritten each night with scored suggestions
drawn from trend signals and from which of your own videos held
attention. **Nothing moves itself into the queue** — you copy the lines
you want. A system that queued its own suggestions is the mass-produced
output YouTube's inauthentic-content policy names.

---

## Settings

All of them are read from the environment: a GitHub **repository
variable**, a **secret**, or `.env` locally. A variable and a secret of
the same name are interchangeable — whichever exists is used.

Prefer variables for anything that is not a credential. GitHub redacts a
secret's *value* from logs, so a secret whose value is `true` blanks the
word "true" out of every line a run prints.

### Credentials — secrets

| Name | For |
|---|---|
| `GEMINI_API_KEY` | writing stories |
| `GROQ_API_KEY` | writing stories when Gemini is down |
| `CLOUDFLARE_AI_TOKEN` | drawing pictures |
| `HUGGINGFACE_TOKEN` | drawing pictures, second choice |
| `R2_ACCOUNT_ID` `R2_BUCKET` `R2_ACCESS_KEY_ID` `R2_SECRET_ACCESS_KEY` | storage |
| `YOUTUBE_TOKEN_JSON` | publishing |
| `SMTP_APP_PASSWORD` | sending you mail |

### Behaviour — variables

| Name | Default | What it does |
|---|---|---|
| `AUTO_APPROVE_GATE_1` | off | lets a timer clear the script gate |
| `AUTO_APPROVE_GATE_2` | off | lets a timer clear the publish gate |
| `YOUTUBE_PRIVACY` | `private` | `public` once you are ready |
| `SCRIPT_ORDER` | `gemini,groq,ollama` | which model writes, in order |
| `CONTENT_GATE` | `block` | `block`, `warn` or `off` — see below |
| `R2_RETAIN_DAYS` | 7 | how long a published video is kept |
| `R2_IMAGE_RETAIN_DAYS` | 1 | how long the picture library is kept |
| `IMAGE_STYLE` | from the profile | **overrides the profile when set** |
| `YOUTUBE_SCHEDULE` | **on** | upload private, let YouTube release it at the slot. `0` publishes immediately |
| `PUBLISH_SLOTS` | `12:00,19:00` | release times, in `CHANNEL_TZ` |
| `CHANNEL_TZ` | `America/New_York` | whose clock the slots mean |
| `QUEUE_LOW_AT` | 10 | when the mail starts proposing new stories |
| `SMTP_HOST` `SMTP_PORT` `SMTP_USER` `ALERT_EMAIL` | — | where mail goes |

A typo in a setting falls back to the safe value, never to "off".

---

## The gates

Two, and neither can be skipped by a flag. They are enforced in
`pipeline/gates.py`, which the CLI and the dashboard both call.

**Gate 1** sits between the script and the render. **Gate 2** sits
between the video and the world.

`pipeline/gates.py` refuses to clear either when `GITHUB_EVENT_NAME` is
`schedule` — a timer is not a person — *unless* you have left standing
approval with `AUTO_APPROVE_GATE_1` or `AUTO_APPROVE_GATE_2`. That is a
decision you made once, recorded on every episode it clears, and
revoked by removing the variable.

### The content gate

`CONTENT_GATE` is separate and is about language, not quality.

* **Blocked** — profanity, slurs, sexual content, drugs, self-harm.
  Stops the episode. Worth losing a slot over.
* **Harsh** — *perished*, *slaughtered*, *beaten to death*. On a
  children's channel the writer is asked once for a gentler telling,
  and if the wording survives, **the story still publishes.** These are
  the Panchatantra and the Jataka; animals are eaten in them.

Extra blocked terms go in `data/blocked_words.txt`, read every run. No
deploy needed.

---

## Commands

```
python run.py new --id <id> --title "..."   create an episode
python run.py <id>                          run it to the next gate
python run.py <id> --approve-script         clear gate 1
python run.py <id> --approve                clear gate 2
python run.py <id> --status                 where it got to
python run.py <id> --stage images --redraw 3,14   draw those scenes again

python run.py analytics --collect           fetch YouTube's figures
python run.py analytics                     rank your stories by retention
python run.py candidates                    propose what to make next
python run.py trends                        what is being discussed
python run.py archive                       what the bucket holds
python run.py archive --prune               expire what is past its age
python run.py doctor                        check this machine
python run.py dashboard                     the control panel, on :8765
```

---

## How a video gets made

| Stage | What it does |
|---|---|
| `export` | freezes a snapshot so a re-render never re-queries anything |
| `script` | writes the story, retrying a malformed answer up to `SCRIPT_TRIES` |
| `scrub` | refuses to continue if a secret reached the text |
| `voice` | Kokoro narrates the whole script in one take |
| `images` | draws every scene; borrows from the library when a provider refuses |
| `charts` | builds each frame |
| `captions` | word timings from the rendered audio |
| `assemble` | FFmpeg: clips, motion, music, ambience, transitions |
| `metadata` | title, description, tags, disclaimer |
| `thumbnail` | three candidates |
| `shorts` | the vertical cut |
| `upload` | YouTube |
| `instagram` | Reels — written, not configured |

Durations are measured from the rendered audio, never estimated. The
whole episode holds to a 50 ms sync budget.

**Pictures:** Cloudflare first, then HuggingFace, then Pollinations.
Every drawn picture is kept in a library keyed by its prompt, so a
repeated subject is reused rather than redrawn. When every provider
refuses — which happens — a scene borrows the closest picture rather
than rendering a wall of text, and never the same one twice while an
unused one remains.

---

## Layout

```
pipeline/            stages, manifest, gates, archive, analytics
  stages/            the thirteen above
  voices/            kokoro, cloned, silent
  recipes/           story (no data), fee_drag, incident_log
profiles/
  storyboard_shorts/ the live one: 9:16, 3D style, kids' fables
  storyboard/        its 16:9 sibling
  engineering/ trading/   earlier subjects, still runnable
stories/QUEUE.md     titles waiting to be made
stories/CANDIDATES.md  suggestions, rewritten nightly
data/blocked_words.txt extra terms the content gate refuses
tests/               973 tests: real sockets, real servers, real
                     FFmpeg — but nothing outside this machine
```

### Where to change things

| Want to change | Edit |
|---|---|
| How stories are written | `STORY_CONTRACT` in `pipeline/stages/script_gen.py` |
| What the pictures look like | `IMAGE_STYLE` in `profiles/storyboard_shorts/__init__.py` |
| Story length, scene pace | the shape lines in `STORY_CONTRACT` |
| Hashtags, title suffix, `AUDIENCE` | `profiles/storyboard_shorts/__init__.py` |
| Colours, fonts | `profiles/storyboard/style.py` |
| Resolution, loudness, tolerances | `pipeline/config.py` |
| A new subject entirely | a new `profiles/<name>/` — the core is topic-agnostic |

---

## Storage

Cloudflare R2, on two clocks.

* `record/` — manifests, scripts, metadata, analytics. **Never
  expires.** A video can be re-rendered from these; they cannot be
  recovered from a video.
* `episodes/` — the rendered videos. Removed once posted and past
  `R2_RETAIN_DAYS`. Never before posting: an unpublished video past its
  retention is work nobody has judged being deleted on a timer.
* `library/` — the drawn pictures, on `R2_IMAGE_RETAIN_DAYS`.

---

## Four things that will bite

**A blank variable is not an unset one.** GitHub writes a workflow's
whole `env:` block whether the secrets exist or not, so an unset
variable arrives as `""`. `pipeline/__init__.py` drops blanks at import
so defaults apply. Without that, `int("")` once killed a run inside the
error reporter and hid the real failure.

**A third-party exception must be wrapped.** `recovery.with_retry`
catches `PipelineError`. Google's `DeadlineExceeded` is not one, so
every 504 escaped the retry entirely and was reported as failing "in
pipeline" with no stage. Anything crossing into this pipeline from a
library gets wrapped, or the machinery silently does not apply.

**A `continue-on-error` step reports success after failing.** Every one
has an id, its outcome is read, and the result mail says `(degraded)`
with what was lost. Adding a new one without that is a lie waiting to
happen — a test refuses it.

**Free models retire without telling you.** Groq decommissioned the
default model in August; every call to the fallback returned 404 for
weeks while Gemini quietly caught it. A 404 now lists the models your
key can actually use.

---

## Setup, if you ever need it locally

```
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-voice.txt -r requirements-publish.txt
python run.py doctor
```

FFmpeg must be on PATH — `winget install Gyan.FFmpeg` or `brew install ffmpeg`.

To connect a YouTube channel: `python run.py connect`. It refuses if a
token already exists or a flow is already running; `--force` overrides.
For analytics, grant the wider read-only scope once:

```
YOUTUBE_ANALYTICS=1 python run.py connect --force
```

then copy `secrets/youtube_token.json` into the `YOUTUBE_TOKEN_JSON`
secret.
