"""Reading a model's answer when it is not the clean JSON verdict asked for.

Small local models answer in prose, and any model's answer can be cut off at
its token limit. Pure text functions, so :class:`~.base.BaseAnalyzer` can ask
two questions of such an answer: does it still state a verdict
(:func:`recover_verdict`), and which of the configured suspicious keywords
does it actually assert rather than deny (:func:`asserted_keywords`).

Both lean the same way: a keyword is only set aside when the words between it
and the denial are ones known to carry the denial through, so anything
unfamiliar still counts.
"""

from __future__ import annotations

import json
import math
import re

#: The summary recorded for an answer that gives a verdict and nothing to show.
NO_DESCRIPTION = "The model gave its verdict without a description."

# A "suspicious" field as JSON writes it, or as a line of its own in prose.
# Anchored to the start of a line or field so that a model restating its rules
# ("... means suspicious=false") is not read as its verdict.
_SUSPICIOUS_FIELD_RE = re.compile(
    r"(?:^|[{,\n])[ \t*#>-]*[\"']?suspicious[\"']?\**\s*[:=][\s*]*[\"']?"
    r"(true|false|yes|no)\b[\"']?\**(?=\s*(?:$|[,.;}\n]))",
    re.IGNORECASE,
)
_CONFIDENCE_FIELD_RE = re.compile(
    r"(?:^|[{,\n])[ \t*#>-]*[\"']?confidence[\"']?\**\s*[:=][\s*]*[\"']?"
    r"(\d+(?:\.\d+)?|\.\d+)",
    re.IGNORECASE,
)
# The closing quote is optional: a cut-off answer usually ends inside it.
_DESCRIPTION_FIELD_RE = re.compile(
    r"[\"']description[\"']\s*:\s*\"((?:[^\"\\]|\\.)*)", re.IGNORECASE
)
# An answer that opens a brace, and one that holds a quoted key after one.
_OPENS_BRACE_RE = re.compile(r"^\s*(?:```(?:json)?\s*)?\{")
_QUOTED_KEY_RE = re.compile(r"\{\s*[\"']\w+[\"']\s*:")

# Where one statement ends and a denial in it stops applying.
_CLAUSE_BREAK_RE = re.compile(
    r"[.!?;:\n(){}\[\]]|\b(?:but|however|although|though|yet|except|and|while)\b"
)
_WORD_RE = re.compile(r"[a-z0-9'’-]+|,")
_NEGATORS = frozenset(
    {"no", "not", "nothing", "without", "never", "none", "nobody", "neither", "nor"}
    | {"cannot"}
)
#: Words a denial reaches across ("no visible signs of any ...").
_CARRIERS = frozenset(
    {
        "a",
        "about",
        "action",
        "actions",
        "activity",
        "activities",
        "actually",
        "acting",
        "all",
        "an",
        "any",
        "anyone",
        "anything",
        "apparent",
        "appear",
        "appeared",
        "appears",
        "are",
        "at",
        "attempt",
        "attempted",
        "attempts",
        "be",
        "been",
        "behavior",
        "behaviors",
        "behaviour",
        "behaviours",
        "being",
        "clear",
        "conduct",
        "considered",
        "currently",
        "deemed",
        "detected",
        "doing",
        "engaged",
        "evidence",
        "found",
        "hint",
        "hints",
        "immediately",
        "in",
        "indication",
        "indications",
        "indicative",
        "inherently",
        "instance",
        "intent",
        "is",
        "it",
        "kind",
        "like",
        "look",
        "looked",
        "looks",
        "necessarily",
        "observed",
        "obvious",
        "of",
        "one",
        "or",
        "other",
        "particularly",
        "possible",
        "potential",
        "seem",
        "seemed",
        "seems",
        "seen",
        "see",
        "show",
        "showing",
        "shown",
        "shows",
        "sign",
        "signs",
        "sort",
        "suggest",
        "suggestion",
        "suggests",
        "the",
        "this",
        "to",
        "type",
        "visible",
        "was",
        "were",
    }
)
# "nothing here is suspicious" -- but not "should not be there is trespassing".
_AFTER_NEGATOR_ONLY = frozenset({"here", "there"})
# "theft, vandalism or ..." -- a comma only carries a denial through a list.
_LIST_GOES_ON_RE = re.compile(r"[\w-]*(?:, ?[\w-]+(?: [\w-]+)?)*,? ?\b(?:or|nor)\b")
# The denial that follows the keyword, or the activity it describes:
# "suspicious activity: none", "theft was not observed." -- the latter only
# where the statement ends there ("was not seen leaving" denies nothing).
_SUBJECT = r"[\w-]*(?: (?:activity|behaviou?r|signs?))?"
_DENIED_VALUE_RE = re.compile(
    _SUBJECT + r"\** ?[:=][ *\"']*(?:none|no|false)\b(?=[ \"'*]*(?:$|[,.;}\n]))"
)
_NOT_OBSERVED_RE = re.compile(
    _SUBJECT + r" (?:(?:was|were|is|are|has|have) )?"
    r"(?:not (?:been )?(?:observed|detected|present|seen|found|noted)|absent)"
    r"(?= ?(?:$|[.;\n]))"
)


def looks_like_json(response: str) -> bool:
    """Whether *response* was meant to be a JSON object, whole or not."""
    return bool(_OPENS_BRACE_RE.search(response) or _QUOTED_KEY_RE.search(response))


def recover_verdict(response: str) -> tuple[bool, float, str] | None:
    """The ``(suspicious, confidence, description)`` still readable in an
    answer that is not valid JSON, or ``None`` when it states no verdict.

    Confidence is 0.0 and description empty when the answer gives neither. If
    it states both verdicts, suspicious wins.
    """
    stated = [m.group(1).lower() for m in _SUSPICIOUS_FIELD_RE.finditer(response)]
    if not stated:
        return None
    suspicious = any(value in ("true", "yes") for value in stated)
    confidence = 0.0
    if found := _CONFIDENCE_FIELD_RE.search(response):
        value = float(found.group(1))
        confidence = 0.0 if math.isnan(value) else max(0.0, min(1.0, value))
    description = ""
    if found := _DESCRIPTION_FIELD_RE.search(response):
        try:
            description = str(json.loads(f'"{found.group(1)}"', strict=False))
        except json.JSONDecodeError:
            # Cut off part way through an escape.
            description = found.group(1)
    return suspicious, confidence, description.strip()


def asserted_keywords(text: str, keywords: list[str]) -> list[str]:
    """Which of *keywords* *text* mentions at least once without denying it.

    *keywords* are lower case and matched anywhere, as part of a word too.
    """
    lower = text.lower()
    keywords = [k for k in keywords if k]
    any_keyword = "|".join(
        re.escape(k) for k in sorted(keywords, key=len, reverse=True)
    )
    return [
        keyword
        for keyword in keywords
        if any(
            not _is_denied(lower, found.start(), found.end(), any_keyword)
            for found in re.finditer(re.escape(keyword), lower)
        )
    ]


def _is_denied(text: str, start: int, end: int, any_keyword: str) -> bool:
    """Whether the mention of a keyword at ``text[start:end]`` is denied."""
    if _DENIED_VALUE_RE.match(text, end) or _NOT_OBSERVED_RE.match(text, end):
        return True
    word_start = start
    while word_start and (
        text[word_start - 1].isalnum() or text[word_start - 1] == "-"
    ):
        word_start -= 1
    if text[word_start:start] in ("un", "non-", "not-"):
        return True

    clause = _CLAUSE_BREAK_RE.split(text[:word_start])[-1]
    # A neighbouring keyword is part of the same list, whatever it says.
    clause = re.sub(rf"(?:{any_keyword})[\w-]*", "other", clause)
    words = _WORD_RE.findall(clause)
    negator = _reaching_negator(words)
    if negator is None:
        return False
    return (
        "," not in words[negator + 1 :]
        or "or" in words
        or _LIST_GOES_ON_RE.match(text, end) is not None
    )


def _reaching_negator(words: list[str]) -> int | None:
    """Where the denial is that reaches past the end of *words*, if one does."""
    for index in range(len(words) - 1, -1, -1):
        word = words[index]
        if word in _NEGATORS or word.endswith(("n't", "n’t")):
            return index
        if not _carries_denial(words, index):
            break
    return None


def _carries_denial(words: list[str], index: int) -> bool:
    """Whether a denial before ``words[index]`` reaches past that word."""
    word = words[index]
    if word in _AFTER_NEGATOR_ONLY:
        return index > 0 and words[index - 1] in _NEGATORS
    return word == "," or word in _CARRIERS
