"""The same video in another language, without drawing it twice.

Pictures are the expensive part: the free image allowance is counted in
pictures, and a second language needs none of them. The script is
written once, the pictures are drawn once, and the only extra cost is
narration and a render -- so a Hindi edition of an English video is very
nearly free, which is the whole reason to make one.

Scene count is the contract. Every picture, every caption cue and every
timing in the episode is keyed to a scene index, so a translation that
merges two lines into one or helpfully adds a third breaks the alignment
between what is said and what is on screen. The count is checked, and a
mismatch is a StageError so the writer is asked again rather than the
day's video being lost.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import ConfigError, StageError
from .logging_setup import get


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    voice: str          # a kokoro voice; its first letter is the lang code
    outro: str

    @property
    def suffix(self) -> str:
        return f"-{self.code}"


# Kokoro's Hindi voices are hf_alpha, hf_beta, hm_omega, hm_psi. The
# first letter of the voice name is the language code the engine uses,
# which is why the voice and the language cannot be chosen separately.
LANGUAGES: dict[str, Language] = {
    "hi": Language(
        code="hi",
        name="Hindi",
        voice="hm_psi",
        outro="अगर यह काम आया हो तो चैनल को सब्सक्राइब कीजिए।",
    ),
}


def language(code: str) -> Language:
    try:
        return LANGUAGES[code.strip().lower()]
    except KeyError:
        raise ConfigError(
            f"no language {code!r}; known: {', '.join(sorted(LANGUAGES))}"
        ) from None


def prompt_for(texts: list[str], lang: Language) -> str:
    """Ask for the translation, numbered so it can be checked."""
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1))
    return (
        f"Translate each numbered line into {lang.name}, for a narrator to "
        f"read aloud.\n\n"
        f"RULES\n"
        f"- Return exactly {len(texts)} lines, numbered 1 to {len(texts)}, "
        f"in the same order. Do not merge lines, do not split lines, do not "
        f"add a line. Each line becomes one picture on screen, so the count "
        f"is fixed.\n"
        f"- Translate the meaning, not the words. It is going to be spoken, "
        f"so it has to sound like someone talking, not like a document.\n"
        f"- Keep every number, amount and percentage exactly as it is. "
        f"2% stays 2%, 20 years stays 20 years. The arithmetic is the "
        f"content and a mistranslated figure is a wrong video.\n"
        f"- Keep names of people and places as they are.\n"
        f"- Return only the numbered lines. No preamble, no notes, no "
        f"romanisation.\n\n"
        f"{numbered}\n"
    )


def parse(text: str, expected: int) -> list[str]:
    """The numbered answer, as lines. Raises if the count is wrong."""
    out: dict[int, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        head, _, rest = line.partition(".")
        if not head.isdigit():
            continue
        body = rest.strip()
        if body:
            out[int(head)] = body
    missing = [i for i in range(1, expected + 1) if i not in out]
    if missing:
        raise StageError(
            f"the translation returned {len(out)} of {expected} lines; "
            f"missing {missing[:6]}. Every line is one picture on screen, so "
            f"the count has to match."
        )
    extra = [i for i in out if i > expected]
    if extra:
        raise StageError(
            f"the translation returned line numbers beyond {expected}: "
            f"{extra[:6]}. It added lines that have no picture."
        )
    return [out[i] for i in range(1, expected + 1)]


def looks_untranslated(before: list[str], after: list[str]) -> list[int]:
    """Line numbers that came back unchanged.

    A model that cannot do the language quietly echoes the input, and a
    Hindi edition that is actually English read by a Hindi voice is
    worse than no Hindi edition.
    """
    return [i for i, (a, b) in enumerate(zip(before, after, strict=True), 1)
            if a.strip() == b.strip() and len(a.split()) > 3]


def translate(texts: list[str], code: str = "hi",
              ask=None, log=None) -> list[str]:
    """The same lines in another language, one for one."""
    if not texts:
        return []
    lang = language(code)
    log = log or get(None, "translate")
    if ask is None:
        from .stages.script_gen import write_with_any_model as ask
    lines = parse(ask(prompt_for(texts, lang)), len(texts))
    echoed = looks_untranslated(texts, lines)
    if len(echoed) > len(texts) // 2:
        raise StageError(
            f"{len(echoed)} of {len(texts)} lines came back unchanged, so "
            f"this is not a {lang.name} translation. A {lang.name} voice "
            f"reading English is worse than no {lang.name} edition."
        )
    if echoed:
        log.warning(f"lines {echoed[:6]} came back unchanged; check them")
    return lines
