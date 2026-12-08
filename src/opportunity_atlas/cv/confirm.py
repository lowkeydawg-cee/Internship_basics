"""Turn the dashboard's confirm form into a CandidateProfile.

The form is pre-filled from the CV reading, but only what the candidate submits is
used. Invalid values are refused with a message, never silently fixed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import ValidationError

from opportunity_atlas.cv.reader import CvReading
from opportunity_atlas.domain.models import OpportunityKind
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel, Skill

MAX_SKILLS = 40


@dataclass(frozen=True)
class FormDefaults:
    degree_level: str
    fields_of_study: str
    graduation_year: str
    citizenships: str
    skills: tuple[tuple[str, str], ...]  # (name, CV quote)
    languages: tuple[str, ...]


def defaults_from(reading: CvReading) -> FormDefaults:
    def first(field: str) -> str:
        return next((f.value for f in reading.facts if f.field == field and f.value), "") or ""

    return FormDefaults(
        degree_level=first("degree_level"),
        fields_of_study=first("fields_of_study"),
        graduation_year=first("graduation_year"),
        citizenships=first("citizenships"),
        skills=tuple(
            (f.value, f.quote or "") for f in reading.facts if f.field == "skill" and f.value
        ),
        languages=tuple(f.value for f in reading.facts if f.field == "language" and f.value),
    )


def _codes(raw: str) -> tuple[str, ...]:
    return tuple(c for c in (x.strip().upper() for x in re.split(r"[,\s]+", raw)) if c)


def build_profile(
    form: dict[str, str | list[str]], reading: CvReading
) -> tuple[CandidateProfile | None, str | None]:
    """(profile, None) or (None, the problem to show)."""

    def one(name: str) -> str:
        v = form.get(name, "")
        return (v[0] if isinstance(v, list) and v else v if isinstance(v, str) else "").strip()

    def many(name: str) -> list[str]:
        v = form.get(name, [])
        return [x.strip() for x in ([v] if isinstance(v, str) else v) if x.strip()]

    quotes = {f.value: f.quote for f in reading.facts if f.field == "skill" and f.value}
    skills: list[Skill] = []
    for name in many("skill")[:MAX_SKILLS]:
        if name in quotes:
            skills.append(Skill(name=name, evidence=f"CV: {quotes[name]}"[:200]))
    for extra in re.split(r",", one("extra_skills"))[:MAX_SKILLS]:
        name = extra.strip()[:60]
        if name and name not in {s.name for s in skills}:
            skills.append(Skill(name=name, evidence="added by you on the dashboard"))

    degree = one("degree_level")
    year = one("graduation_year")
    sponsorship = one("needs_sponsorship")
    kinds = [k for k in many("wanted_kinds") if k in {x.value for x in OpportunityKind}]
    try:
        profile = CandidateProfile(
            profile_version=1,
            wanted_kinds=tuple(OpportunityKind(k) for k in kinds)
            or (
                OpportunityKind.INTERNSHIP,
                OpportunityKind.SCHOLARSHIP,
            ),
            degree_level=DegreeLevel(degree) if degree else None,
            fields_of_study=tuple(
                f.strip()[:80] for f in one("fields_of_study").split(";") if f.strip()
            ),
            graduation_year=int(year) if year else None,
            citizenships=_codes(one("citizenships")),
            work_authorized_in=_codes(one("work_authorized_in")),
            needs_sponsorship={"yes": True, "no": False}.get(sponsorship),
            acceptable_countries=_codes(one("acceptable_countries")),
            remote_ok=one("remote_ok") != "no",
            skills=tuple(skills),
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(x) for x in first.get("loc", ()))
        return None, f"{where or 'form'}: {first.get('msg', 'invalid value')}"
    except ValueError as exc:
        return None, str(exc)[:200]
    return profile, None
