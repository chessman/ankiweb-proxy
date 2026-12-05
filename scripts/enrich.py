"""Fill the computed fields of "Eesti sõna" notes, in the format the
estonian-anki skill uses:

  Vormid    principal parts from Vabamorf (estnltk):
              verbs:  ma-infinitive, da-infinitive, present 1st person
                      kuuluma, kuuluda, kuulun
              others: nominative, genitive, partitive singular
                      raamat, raamatu, raamatut
  Lause     the inflected target word is wrapped in <b>...</b>
  LauseAuk  Lause with the bold word replaced by ____
  Meta      part of speech in Estonian, e.g. "tegusõna"

Only empty fields are filled; anything given in the input is kept.
Not computed (no data source here): CEFR level and frequency in Meta,
Rektsioon, Heli, Raske.
"""

from __future__ import annotations

import re
from functools import lru_cache

from estnltk.vabamorf.morf import Vabamorf, synthesize

POS_NAMES = {
    "V": "tegusõna",
    "S": "nimisõna",
    "H": "pärisnimi",
    "A": "omadussõna",
    "C": "omadussõna",
    "U": "omadussõna",
    "G": "omadussõna",
    "D": "määrsõna",
    "K": "kaassõna",
    "J": "sidesõna",
    "P": "asesõna",
    "N": "arvsõna",
    "O": "arvsõna",
    "I": "hüüdsõna",
    "Y": "lühend",
}
GAP = "____"
BOLD = re.compile(r"<b>(.*?)</b>", re.IGNORECASE | re.DOTALL)
WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


@lru_cache(maxsize=1)
def _vm():
    return Vabamorf.instance()


def _analyses(word: str) -> list[dict]:
    return _vm().analyze([word], disambiguate=False)[0]["analysis"]


def _synth(lemma: str, form: str, pos: str) -> str:
    variants = list(dict.fromkeys(synthesize(lemma, form, pos)))
    return "/".join(variants)


def part_of_speech(lemma: str) -> str | None:
    analyses = [a for a in _analyses(lemma) if a["lemma"].lower() == lemma.lower()]
    if not analyses:
        return None
    pos = [a["partofspeech"] for a in analyses]
    if "V" in pos and lemma.endswith("ma"):
        return "V"
    return pos[0]


def principal_parts(lemma: str, pos: str) -> str:
    forms = ["ma", "da", "n"] if pos == "V" else ["sg n", "sg g", "sg p"]
    parts = [_synth(lemma, f, pos) for f in forms]
    if not all(parts):
        return ""
    if len(set(parts)) == 1:  # indeclinable (adverbs, conjunctions, ...)
        return parts[0]
    return ", ".join(parts)


def bold_target(sentence: str, lemma: str) -> str:
    """Wrap the first word whose lemma is `lemma` in <b>...</b>."""
    target = lemma.lower()
    for m in WORD.finditer(sentence):
        if any(a["lemma"].lower() == target for a in _analyses(m.group())):
            return f"{sentence[:m.start()]}<b>{m.group()}</b>{sentence[m.end():]}"
    return sentence


def enrich_sona(fields: dict[str, str], warn) -> None:
    """`fields` maps the note type's field names to values; filled in place."""
    lemma = fields.get("Sõna", "").strip()
    if not lemma or " " in lemma:
        if lemma:
            warn(f"{lemma!r}: multi-word entry, computed fields not filled")
        return
    pos = part_of_speech(lemma)
    if pos is None:
        warn(f"{lemma!r}: not recognised by the morphological analyser (spelling?)")

    if pos and "Vormid" in fields and not fields["Vormid"]:
        fields["Vormid"] = principal_parts(lemma, pos)
    if pos and "Meta" in fields and not fields["Meta"]:
        fields["Meta"] = POS_NAMES.get(pos, "")

    lause = fields.get("Lause", "")
    if lause and not BOLD.search(lause):
        lause = bold_target(lause, lemma)
        if BOLD.search(lause):
            fields["Lause"] = lause
        else:
            warn(f"{lemma!r}: target word not found in Lause; mark it with <b>...</b>")
    if "LauseAuk" in fields and not fields["LauseAuk"] and BOLD.search(fields.get("Lause", "")):
        fields["LauseAuk"] = BOLD.sub(GAP, fields["Lause"])


ENRICHERS = {"eestisona": enrich_sona}
