"""What a runner hands over, and what a runner can actually read.

Both failures here come from the same autopilot run: the first unattended
end-to-end attempt. It died on its first command, and then died a second
time inside the error reporter, which replaced the real message with a
traceback about an SMTP port.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import pipeline
from pipeline import config, notify
from pipeline.recipes import available, get

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


# ---- an unset repository variable arrives as "" ----------------------
#
# GitHub Actions writes the whole `env:` block whether the secrets behind
# it exist or not, so `SMTP_PORT: ${{ secrets.SMTP_PORT }}` with no such
# secret becomes SMTP_PORT="". int("") raises.


def test_blank_variables_are_forgotten(monkeypatch):
    monkeypatch.setenv("NOF_BLANK", "")
    monkeypatch.setenv("NOF_SPACES", "   ")
    monkeypatch.setenv("NOF_REAL", "kept")
    dropped = pipeline.drop_blank_env()
    assert "NOF_BLANK" in dropped and "NOF_SPACES" in dropped
    assert "NOF_REAL" not in dropped
    assert os.getenv("NOF_REAL") == "kept"
    assert os.getenv("NOF_BLANK") is None


def test_blank_variable_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("SMTP_PORT", "")
    pipeline.drop_blank_env()
    assert notify.Channel().port == 587


def test_channel_survives_a_nonsense_port(monkeypatch):
    """The reporter must never raise while being built to report."""
    monkeypatch.setenv("SMTP_PORT", "not-a-port")
    assert notify.Channel().port == 587


@pytest.mark.parametrize("raw", ["", "  ", "eight", "8.5"])
def test_env_int_falls_back(monkeypatch, raw):
    monkeypatch.setenv("NOF_NUMBER", raw)
    assert config.env_int("NOF_NUMBER", 42) == 42


def test_env_int_reads_a_real_value(monkeypatch):
    monkeypatch.setenv("NOF_NUMBER", " 8 ")
    assert config.env_int("NOF_NUMBER", 42) == 8


@pytest.mark.parametrize("raw", ["", "fast"])
def test_env_float_falls_back(monkeypatch, raw):
    monkeypatch.setenv("NOF_RATE", raw)
    assert config.env_float("NOF_RATE", 1.5) == 1.5


# ---- a runner has the repository and nothing else --------------------


def test_every_recipe_declares_whether_it_needs_local_data():
    for name in available():
        assert isinstance(get(name).needs_local_data, bool), name


def test_the_story_recipe_reads_nothing():
    data = get("story").export()
    assert data and data["kind"] == "story"
    assert not get("story").needs_local_data


def _default_recipes() -> dict[str, str]:
    """Each workflow's default recipe, as the YAML spells it."""
    found = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"--recipe\s+(?:\"?\$\{\{[^}]*\|\|\s*'([a-z_]+)'"
                                 r"[^}]*\}\}\"?|([a-z_]+))", text):
            found[path.name] = match.group(1) or match.group(2)
    return found


def test_a_workflow_defaults_to_a_recipe_a_fresh_clone_can_run():
    """The bug this file is named for.

    `autopilot.yml` named `incident_log`, whose data file is gitignored,
    so the very first command of every unattended run raised before the
    story was written. Nothing caught it because nothing asked whether a
    runner could read what the recipe reads.
    """
    defaults = _default_recipes()
    assert defaults, "no workflow names a recipe; the pattern must have changed"
    for workflow, recipe in defaults.items():
        assert recipe in available(), f"{workflow}: unknown recipe {recipe!r}"
        assert not get(recipe).needs_local_data, (
            f"{workflow} defaults to {recipe!r}, which reads a file that is "
            f"not in git. A runner checks out the repository and nothing "
            f"else, so that run fails before it writes a word."
        )


# ---- a setting put in the other list must still work -----------------
#
# The gates were created as repository *secrets* while the workflows read
# `vars.*`. Nothing failed: the runner simply received an empty string,
# the gate stayed shut, and no video was published for a reason nobody
# could see from the log.


def test_every_variable_falls_back_to_a_secret():
    bare = re.compile(r"\$\{\{\s*vars\.([A-Z0-9_]+)\s*\}\}")
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for match in bare.finditer(path.read_text(encoding="utf-8")):
            raise AssertionError(
                f"{path.name} reads vars.{match.group(1)} with no fallback. "
                f"Write `${{{{ vars.X || secrets.X }}}}`, so the setting "
                f"works from whichever list it was put in."
            )


def test_every_secret_falls_back_to_a_variable():
    """The converse, for the same reason.

    SMTP_HOST is not a credential and belongs in the variables list,
    where a workflow reading only `secrets.SMTP_HOST` would never see
    it -- and the symptom is an unattended channel that cannot tell
    anybody anything.
    """
    bare = re.compile(r"\$\{\{\s*secrets\.([A-Z0-9_]+)\s*\}\}")
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for match in bare.finditer(path.read_text(encoding="utf-8")):
            raise AssertionError(
                f"{path.name} reads secrets.{match.group(1)} with no "
                f"fallback. Write `${{{{ secrets.X || vars.X }}}}`."
            )


def test_no_step_condition_reads_secrets():
    """GitHub does not give a step `if` the `secrets` context.

    Such a condition is not an error -- it is silently false forever,
    which for the publish step means a channel that never posts.
    """
    pattern = re.compile(r"^\s*if:.*secrets\.", re.MULTILINE)
    for path in sorted(WORKFLOWS.glob("*.yml")):
        found = pattern.findall(path.read_text(encoding="utf-8"))
        assert not found, (
            f"{path.name}: a step `if` cannot see `secrets`; it would be "
            f"false forever. Read the job's `env` instead: {found}"
        )


# ---- a step allowed to fail must be noticed --------------------------
#
# `continue-on-error` is right for a step whose failure should not kill
# the run, and it also paints the step green. The picture library failed
# to download on the first run that got that far; the step reported
# success, the video came out as walls of text, and nothing said why.


def test_a_step_allowed_to_fail_is_watched():
    import yaml

    workflow = yaml.safe_load(
        (WORKFLOWS / "autopilot.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["make"]["steps"]
    body = "\n".join(str(s.get("run", "")) for s in steps)

    for step in steps:
        if not step.get("continue-on-error"):
            continue
        name = step.get("name", "?")
        # The reporting step is the thing doing the watching; it cannot
        # watch itself, and its failure is already visible as no mail.
        if name == "Say what happened":
            continue
        assert step.get("id"), (
            f"{name!r} may fail silently and has no id, so nothing can "
            f"read its outcome"
        )
        assert f"steps.{step['id']}.outcome" in body, (
            f"{name!r} may fail silently and no step reads "
            f"steps.{step['id']}.outcome; a green step that failed is a "
            f"lie told to the only person reading"
        )


# ---- the model needs longer than the client's default ----------------


def test_gemini_is_given_a_deadline_it_can_meet(monkeypatch):
    """Scheduled runs died on "504 Deadline Exceeded".

    The client's own deadline is far shorter than a twenty-five scene
    story takes. HttpOptions counts in milliseconds.
    """
    from pipeline.stages import script_gen

    _asked, seen = _fake_genai(monkeypatch)
    monkeypatch.delenv("GEMINI_TIMEOUT_SEC", raising=False)

    script_gen._ask_gemini("write a story")
    assert seen["http_options"] == {"timeout": 300_000}, (
        "the call went out on the client's own short deadline"
    )


def test_the_gemini_deadline_is_settable(monkeypatch):
    from pipeline.stages import script_gen

    _asked, seen = _fake_genai(monkeypatch)
    monkeypatch.setenv("GEMINI_TIMEOUT_SEC", "90")
    script_gen._ask_gemini("write a story")
    assert seen["http_options"] == {"timeout": 90_000}


def test_the_data_engine_uses_the_same_transport(monkeypatch):
    """Two copies of a client is two places to migrate next time."""
    from pipeline.stages import script_gen

    asked, seen = _fake_genai(monkeypatch)
    monkeypatch.setenv("GEMINI_MODEL", "primary")
    monkeypatch.setattr(script_gen, "_prompt", lambda m, d, p: "a prompt")
    script_gen._from_gemini(_story_manifest(), {"title": "x"}, None)
    assert asked == ["primary"]
    assert seen["http_options"], "the shared deadline was not applied"


def _fake_genai(monkeypatch, failing: set[str] = frozenset()):
    """A stand-in for `google.genai`, which is what the code imports now.

    Faked rather than reached: these tests must never touch the network,
    and after the migration they briefly did -- five of them called
    Google with an invalid key and failed on the reply.

    Returns (asked, seen): the model names requested, and what the
    client was built with.
    """
    import sys
    import types as _t

    asked, seen = [], {}

    class FakeModels:
        def generate_content(self, model=None, contents=None, config=None):
            asked.append(model)
            if model in failing:
                raise RuntimeError("504 Deadline Exceeded")
            return _t.SimpleNamespace(text="# A story\n")

    class FakeClient:
        def __init__(self, api_key=None, http_options=None):
            seen["api_key"] = api_key
            seen["http_options"] = http_options
            self.models = FakeModels()

    fake_types = _t.ModuleType("google.genai.types")
    fake_types.HttpOptions = lambda timeout=None: {"timeout": timeout}
    fake_genai = _t.ModuleType("google.genai")
    fake_genai.Client = FakeClient
    fake_genai.types = fake_types

    # A whole fake package, not an attribute on the real one. The real
    # google-genai is installed only where a story is actually written,
    # so `import google` fails on the test runner -- which is how six
    # of these passed here and failed in CI.
    fake_google = _t.ModuleType("google")
    fake_google.genai = fake_genai
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_types)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    return asked, seen


def test_a_second_model_is_asked_when_the_first_gives_up(monkeypatch):
    """Three scheduled runs died on a 504 from the service itself.

    The request already had 300 seconds; retrying the same overloaded
    model is retrying the same overload.
    """
    from pipeline.stages import script_gen

    asked, _seen = _fake_genai(monkeypatch, failing={"primary"})
    monkeypatch.setenv("GEMINI_MODEL", "primary")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "spare")
    assert script_gen._ask_gemini("write a story").startswith("# A story")
    assert asked == ["primary", "spare"]


def test_without_a_fallback_the_failure_is_raised(monkeypatch):
    from pipeline.stages import script_gen

    _fake_genai(monkeypatch, failing={"primary"})
    monkeypatch.setenv("GEMINI_MODEL", "primary")
    monkeypatch.delenv("GEMINI_FALLBACK_MODEL", raising=False)
    try:
        script_gen._ask_gemini("write a story")
    except RuntimeError as exc:
        assert "504" in str(exc)
    else:
        raise AssertionError("the failure was swallowed")


def test_the_same_model_twice_is_not_a_fallback(monkeypatch):
    """Naming the primary as the spare must not double the wait."""
    from pipeline.stages import script_gen

    asked, _seen = _fake_genai(monkeypatch, failing={"primary"})
    monkeypatch.setenv("GEMINI_MODEL", "primary")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "primary")
    try:
        script_gen._ask_gemini("write a story")
    except RuntimeError:
        pass
    assert asked == ["primary"]


# ---- Gemini first, Groq when Gemini cannot -----------------------------


def _story_manifest():
    from pipeline.manifest import Manifest

    m = Manifest.new("e1", recipe="story", profile="storyboard_shorts",
                     voice="chandan_en", title="The Talkative Tortoise")
    return m


def test_groq_is_asked_only_after_gemini_fails(monkeypatch):
    """A healthy day must cost exactly one request.

    Gemini's prose is the register this channel was tuned to; Groq is
    there because one scheduled run in four died on a 504.
    """
    from pipeline.stages import script_gen

    called = []

    def gemini(prompt):
        called.append("gemini")
        raise RuntimeError("504 Deadline Exceeded")

    def groq(prompt):
        called.append("groq")
        return "# A story\n"

    monkeypatch.setattr(script_gen, "_ask_gemini", gemini)
    monkeypatch.setattr(script_gen, "_ask_groq", groq)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    assert script_gen._from_story(_story_manifest(), None) == "# A story\n"
    assert called == ["gemini", "groq"]


def test_groq_is_not_asked_when_gemini_works(monkeypatch):
    from pipeline.stages import script_gen

    called = []
    monkeypatch.setattr(script_gen, "_ask_gemini",
                        lambda p: called.append("gemini") or "# A story\n")
    monkeypatch.setattr(script_gen, "_ask_groq",
                        lambda p: called.append("groq") or "# Wrong\n")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    script_gen._from_story(_story_manifest(), None)
    assert called == ["gemini"], "the fallback ran on a healthy day"


def test_when_everything_fails_the_reason_survives(monkeypatch):
    """Carried in this pipeline's own error, so the retry can see it.

    Superseding "the first failure is raised": the first one is not
    necessarily the one worth acting on, and a foreign exception type
    flies straight past `with_retry`.
    """
    from pipeline.errors import PipelineError
    from pipeline.stages import script_gen

    monkeypatch.setattr(script_gen, "_ask_gemini",
                        lambda p: (_ for _ in ()).throw(
                            RuntimeError("504 Deadline Exceeded")))
    monkeypatch.setattr(script_gen, "_ask_groq",
                        lambda p: (_ for _ in ()).throw(
                            RuntimeError("groq is down")))
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("SCRIPT_ORDER", raising=False)

    try:
        script_gen._from_story(_story_manifest(), None)
    except PipelineError as exc:
        assert "504" in str(exc)
        assert str(exc).count("groq:") == 1, f"named twice: {exc}"
    else:
        raise AssertionError("both failed and nothing was raised")


def test_groq_alone_is_enough(monkeypatch):
    from pipeline.stages import script_gen

    monkeypatch.setattr(script_gen, "_ask_groq", lambda p: "# A story\n")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "y")
    assert script_gen._from_story(_story_manifest(), None) == "# A story\n"


def test_no_model_at_all_says_which_keys_would_do(monkeypatch):
    from pipeline.errors import ConfigError
    from pipeline.stages import script_gen

    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OLLAMA_HOST"):
        monkeypatch.delenv(name, raising=False)
    try:
        script_gen._from_story(_story_manifest(), None)
    except ConfigError as exc:
        assert "GROQ_API_KEY" in str(exc) and "GEMINI_API_KEY" in str(exc)
    else:
        raise AssertionError("a missing model was not reported")


def test_the_writer_order_is_settable(monkeypatch):
    """So the fallback can be exercised on purpose.

    A second model reached only when the first fails is a second model
    nobody has tested, and the moment you find out it was misconfigured
    is the moment you needed it.
    """
    from pipeline.stages import script_gen

    called = []
    monkeypatch.setattr(script_gen, "_ask_gemini",
                        lambda p: called.append("gemini") or "# A story\n")
    monkeypatch.setattr(script_gen, "_ask_groq",
                        lambda p: called.append("groq") or "# A story\n")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("SCRIPT_ORDER", "groq,gemini")

    script_gen._from_story(_story_manifest(), None)
    assert called == ["groq"]


def test_an_unknown_writer_is_refused(monkeypatch):
    from pipeline.errors import ConfigError
    from pipeline.stages import script_gen

    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("SCRIPT_ORDER", "gemini,gpt5")
    try:
        script_gen._from_story(_story_manifest(), None)
    except ConfigError as exc:
        assert "gpt5" in str(exc)
    else:
        raise AssertionError("a typo in SCRIPT_ORDER was accepted")


def test_the_groq_request_identifies_itself(monkeypatch):
    """Groq sits behind Cloudflare, which refuses urllib's default.

    The first run against Groq came back "403 error code: 1010" -- a
    bot block returned before Groq saw the request at all, which reads
    exactly like a bad key and is not one.
    """
    import urllib.request

    from pipeline.stages import script_gen

    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"# A story\\n"}}]}'

    def fake_urlopen(request, timeout=None):
        seen["headers"] = dict(request.header_items())
        seen["url"] = request.full_url
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")
    script_gen._ask_groq("write a story")

    lowered = {k.lower(): v for k, v in seen["headers"].items()}
    assert lowered.get("User-agent".lower()), (
        "no User-Agent: Cloudflare refuses the request with 1010 before "
        "Groq ever sees the key"
    )
    assert lowered["authorization"] == "Bearer gsk_x"
    assert seen["url"].startswith("https://api.groq.com/")


def test_a_retryable_failure_is_the_one_raised(monkeypatch):
    """Raising whichever failed first threw away the useful one.

    Groq was refused at Cloudflare's door with a 403, which is not
    retryable. Gemini returned 504, which is. The 403 was raised, the
    retry said "unrecognised, so not retried", and the run was lost.
    """
    from pipeline.errors import StageError
    from pipeline.recovery import classify
    from pipeline.stages.script_gen import _worth_raising

    exc = _worth_raising([
        ("groq", StageError("could not reach groq: HTTP Error 403: Forbidden")),
        ("gemini", StageError("504 Deadline Exceeded")),
    ])
    assert classify(exc).retry_now, "the run would not be retried"
    assert "504" in str(exc)
    assert "groq" in str(exc), "the other failure must still be readable"


def test_the_only_failure_is_raised_unchanged(monkeypatch):
    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _worth_raising

    only = StageError("groq refused the key")
    assert _worth_raising([("groq", only)]) is only


def test_all_failures_hopeless_still_raises_one(monkeypatch):
    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _worth_raising

    exc = _worth_raising([
        ("groq", StageError("groq refused the key")),
        ("gemini", StageError("GEMINI_API_KEY is wrong")),
    ])
    assert "refused the key" in str(exc) or "GEMINI_API_KEY" in str(exc)


def test_a_google_failure_reaches_the_retry_machinery(monkeypatch):
    """Every Gemini 504 escaped the retry entirely, and nobody noticed.

    `with_retry` catches PipelineError. google.api_core's
    DeadlineExceeded is not one, so it flew past, was reported as
    failing "in pipeline" with no stage, and was retried zero times --
    though `classify` calls it transient and a second attempt often
    works.
    """
    from pipeline.errors import PipelineError
    from pipeline.recovery import classify
    from pipeline.stages.script_gen import _as_stage_error

    class DeadlineExceeded(Exception):
        pass

    wrapped = _as_stage_error("gemini", DeadlineExceeded("504 Deadline Exceeded"))
    assert isinstance(wrapped, PipelineError), (
        "with_retry will not see this, so it will never be retried"
    )
    assert classify(wrapped).retry_now
    assert "504" in str(wrapped), "classify reads the text; keep it whole"
    assert "gemini" in str(wrapped)


def test_a_pipeline_error_is_passed_through_unchanged():
    from pipeline.errors import StageError
    from pipeline.stages.script_gen import _as_stage_error

    own = StageError("groq refused the key")
    assert _as_stage_error("groq", own) is own


def test_both_writers_failing_is_retried_and_names_both(monkeypatch):
    from pipeline.recovery import classify
    from pipeline.stages import script_gen

    class DeadlineExceeded(Exception):
        pass

    monkeypatch.setattr(script_gen, "_ask_gemini",
                        lambda p: (_ for _ in ()).throw(
                            DeadlineExceeded("504 Deadline Exceeded")))
    monkeypatch.setattr(script_gen, "_ask_groq",
                        lambda p: (_ for _ in ()).throw(
                            script_gen.StageError("groq refused the key")))
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("SCRIPT_ORDER", raising=False)

    try:
        script_gen._from_story(_story_manifest(), None)
    except Exception as exc:
        assert classify(exc).retry_now, "the run would not be retried"
        assert "504" in str(exc) and "groq" in str(exc)
    else:
        raise AssertionError("both failed and nothing was raised")


def test_the_manifest_records_which_model_wrote_it(monkeypatch):
    """Nothing recorded the writer, and its absence cost a wrong call.

    A story credited to the fallback had in fact been written by the
    primary, after the fallback 404'd on a model Groq had retired in
    August. The prose was then judged as the fallback's.
    """
    from pipeline.stages import script_gen

    record = {}
    monkeypatch.setattr(script_gen, "_ask_gemini",
                        lambda p: (_ for _ in ()).throw(
                            script_gen.StageError("503 UNAVAILABLE")))
    monkeypatch.setattr(script_gen, "_ask_groq", lambda p: "# A story\n")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("SCRIPT_ORDER", raising=False)

    script_gen._from_story(_story_manifest(), None, record=record)
    assert record == {"written_by": "groq"}


def test_the_primary_is_recorded_too(monkeypatch):
    from pipeline.stages import script_gen

    record = {}
    monkeypatch.setattr(script_gen, "_ask_gemini", lambda p: "# A story\n")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("SCRIPT_ORDER", raising=False)

    script_gen._from_story(_story_manifest(), None, record=record)
    assert record == {"written_by": "gemini"}


def test_a_retired_groq_model_says_what_to_use_instead(monkeypatch):
    """A 404 on a hardcoded model name is a silent fallback failure."""
    import urllib.error
    import urllib.request

    from pipeline.stages import script_gen

    def refuse(request, timeout=None):
        if request.full_url.endswith("/models"):
            class R:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self):
                    return (b'{"data":[{"id":"openai/gpt-oss-120b"},'
                            b'{"id":"qwen/qwen3.6-27b"}]}')
            return R()
        raise urllib.error.HTTPError(
            request.full_url, 404, "Not Found", {},
            __import__("io").BytesIO(b'{"error":{"message":"no such model"}}'))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setenv("GROQ_API_KEY", "y")
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    try:
        script_gen._ask_groq("write a story")
    except script_gen.StageError as exc:
        assert "retired" in str(exc)
        assert "openai/gpt-oss-120b" in str(exc), (
            "the reader must be one setting away from working"
        )
    else:
        raise AssertionError("a retired model was not reported")


def test_no_workflow_pastes_an_input_into_a_script():
    """A dispatch input must reach a script through `env`, never by
    interpolation.

    `wanted = \"\"\"<inputs.title>\"\"\"` sat inside a Python heredoc: a
    title containing a quote would close the string it was pasted into
    and run as code, on a runner holding every secret this project has.
    Only someone with write access can dispatch a workflow, so it was
    never open to the world -- but the habit is cheaper than the
    reasoning about who can reach it.
    """
    import yaml

    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (workflow.get("jobs") or {}).values():
            for step in job.get("steps", []):
                found = PASTED_INPUT.findall(str(step.get("run", "")))
                assert not found, (
                    f"{path.name}, step {step.get('name', '?')!r} pastes "
                    f"{found} into a script. Pass it through `env:` and "
                    f"read the variable instead."
                )


PASTED_INPUT = re.compile(r"\$\{\{\s*(?:inputs|github\.event)\.[^}]+\}\}")


def test_the_guard_recognises_the_shape_it_is_looking_for():
    """So a passing suite means the check works, not that it is blind."""
    bad = 'wanted = """${{ inputs.title }}""".strip()'
    good = 'wanted = os.getenv("WANTED_TITLE", "").strip()'
    assert PASTED_INPUT.search(bad)
    assert not PASTED_INPUT.search(good)
    assert PASTED_INPUT.search('if [ "${{ github.event.inputs.x }}" ]')


def test_the_autopilot_cannot_race_itself():
    """Two runs publish the same story twice.

    Both restore the same records, both ask the queue for the same next
    title, and episode_id_for hashes the title -- so there is nothing
    downstream that notices. On 2026-12-01 a missed slot was being
    recovered by hand, the button was pressed twice, and two runs were
    in flight at once; one had to be cancelled from the browser.

    cancel-in-progress must stay false: a run that is already rendering
    has spent image quota, and throwing that away to start again is
    worse than waiting.
    """
    import yaml

    # Every workflow that publishes, commits or prunes. The dead ones
    # (publish, render, story) are left alone deliberately -- they are
    # on the list to delete, and guarding them would imply otherwise.
    for name in ("autopilot", "publish-due", "analytics", "cleanup"):
        workflow = yaml.safe_load(
            (WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))
        guard = workflow.get("concurrency")
        assert guard, f"{name} has no concurrency guard; two runs can collide"
        assert guard["group"] == name
        assert guard.get("cancel-in-progress") is False, (
            f"{name}: cancelling a run in flight throws away work it has "
            f"already paid for"
        )
