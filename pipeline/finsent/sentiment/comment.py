"""What is checked in the short Turkish comment a model writes under a disclosure (``rationale``).

The prompt (``llm.SENTIMENT_SYSTEM``) says how the comment is written. A fast model keeps most of
it and breaks a rule in about one comment in ten, a different one each time, even at temperature
0 (2026-12-06: the same 30 notices scored twice gave the same 30 labels and 25 different texts).
The breaks that matter are few and can be seen in the text itself, so they are looked for here,
and the analyzers ask once more, naming them, when one is found:

* advice, or a word of the scoring scale ("nötr", "skor"): the app gives no advice;
* a comparison with the company's size or turnover, or a maturity, that the notice does not hold
  (the model's own guess, read by the user as a fact);
* a rating agency's notice told as if the grade were its own (the filer is not the subject);
* a comment longer than the list has room for.

Pure functions; no model is called here.
"""
from __future__ import annotations

import re

MAX_WORDS = 45                    # the prompt asks for 40; a few words over is not worth a second call

_ADVICE = re.compile(r"hedef fiyat|tavsiye|fırsat|al[ıi]nmalı|sat[ıi]lmalı|al[ıi]nabilir|sat[ıi]labilir|elde tut|portföye ekle")
_SCALE = re.compile(r"\bnötr|\bskor|\bpuan")
_OWN_GRADE = re.compile(r"\bkendi(?:\s+\S+){0,6}?\s+not(?:u|unu|ları|larını)\b(?!\s+değil)")
# a word stem in the comment that claims something only the notice could know -> the stems one of which the notice must hold
_CLAIMS = (
    (re.compile(r"\bciro|\bölçeğ|\bbüyüklüğüne göre"), ("ciro", "ölçe", "hasılat"),
     "şirketin cirosu ya da ölçeğiyle karşılaştırma yapılmış, bildirimde böyle bir bilgi yok"),
    (re.compile(r"\bvadeli|\bvadesi"), ("vade",), "bir tarih vade diye yazılmış, bildirimde vade geçmiyor"),      # not "orta vadede"
)


def fold(text: str | None) -> str:
    """Lower case the Turkish way (İ -> i, I -> ı): ``str.lower`` alone turns "İHRAÇ" into "i̇hraç"."""
    return (text or "").replace("İ", "i").replace("I", "ı").lower()


def flaws(comment: str | None, source: str | None, company: str | None = None) -> list[str]:
    """What is wrong with a comment, as short Turkish notes a model can be handed back; empty when nothing is.
    ``source`` is the notice as the model was given it, ``company`` the filer's name."""
    text, notice = fold(comment), fold(source)
    out: list[str] = []
    if len(text.split()) > MAX_WORDS:
        out.append(f"yorum {len(text.split())} kelime; en çok 40 kelime olmalı")
    if _ADVICE.search(text):
        out.append("alım satım önerisi ya da yönlendirme gibi okunan bir söz var; yalnızca ne olduğunu ve neyi etkileyebileceğini söyle")
    if _SCALE.search(text):
        out.append("\"nötr\", \"skor\", \"puan\" gibi ölçek sözcükleri kullanılmış")
    for claim, stems, note in _CLAIMS:
        if claim.search(text) and not any(s in notice for s in stems):
            out.append(note)
    if "derecelendirme" in fold(company) and _OWN_GRADE.search(text):
        out.append("bildirimi yapan bir derecelendirme kuruluşu: bildirdiği not kendi notu değil, bir müşterisinin notudur")
    return out


def retry_note(notes: list[str]) -> str:
    """What is added to the user message when the comment is asked for once more."""
    return ("\n\nBu bildirim için ilk yazdığın yorumda (rationale) şu kusurlar vardı; yorumu bunlar olmadan yeniden yaz, "
            "öteki alanları aynı ölçütle doldur:\n" + "\n".join(f"- {n}" for n in notes))
