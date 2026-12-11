"""When two face-recognition models, run on the same face, count it as someone.

``ai_face_recognition_backend: both`` runs FaceNet and SFace on every face. A
face is a household member only if the models *agree* on who, never if either
one says so: two independent models each with a small chance of mistaking a
stranger for a resident would, taken as "either", double that chance, and what
this feeds is the suspicious-flag bypass (see ``analyzer/base.py``). Asking for
agreement can only make the bypass harder to earn than either model alone.

The rule, for one face and the best match each model found for it (above that
model's own bar -- the bars differ because the embedding spaces do):

* models that name different people: nobody;
* one name: that person, if every model that has photos *of them* (and could
  examine the frame) named them too. A model that has no photo of the person
  cannot vouch for or against them, so a person enrolled with one model only --
  everyone, right after switching to ``both`` -- is judged by that model alone,
  exactly as before; a model that says nothing about a person it does know
  withholds the match;
* no name: nobody.

Stdlib only, like ``face_models.py``, so the rule is testable without any of the
optional vision packages.
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["agreed_match", "people_by_model"]

#: One model's best match for a face: ``(name, approved)``, or ``None``.
Match = tuple[str, bool]


def people_by_model(
    enrollments_by_model: Mapping[str, list[dict]],
) -> dict[str, frozenset[str]]:
    """For each enrolled person, the models that hold at least one photo of them."""
    held: dict[str, set[str]] = {}
    for model, rows in enrollments_by_model.items():
        for row in rows:
            held.setdefault(str(row["name"]), set()).add(model)
    return {name: frozenset(models) for name, models in held.items()}


def agreed_match(
    matches: Mapping[str, Match | None],
    held_by: Mapping[str, frozenset[str]],
    unexamined: frozenset[str] = frozenset(),
) -> Match | None:
    """Who the models, together, say this face is, or ``None`` for nobody.

    *matches* has one entry per model that runs (``None``: it found no match,
    or found no such face); *held_by* is :func:`people_by_model`; *unexamined*
    names the models that could not look at this frame at all (not loaded, or
    failed on it), which are left out of the vote so that a model that is down
    leaves the other running alone, as it would be without ``both``. The
    approval returned is the stricter of the models' answers.
    """
    named = [match for match in matches.values() if match is not None]
    names = {name for name, _approved in named}
    if len(names) != 1:
        return None
    (name,) = names
    for model in held_by[name] - unexamined:
        match = matches.get(model)
        if match is None or match[0] != name:
            return None
    return (name, all(approved for _name, approved in named))
