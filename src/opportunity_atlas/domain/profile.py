"""Versioned candidate profile.

Every value here is supplied by the candidate. BackToIt never fills a field in, never
infers one, and never sends the profile to a source. An empty field means "not stated",
and rules that need it return UNCLEAR rather than guessing.
"""

from __future__ import annotations

import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from opportunity_atlas.domain.models import OpportunityKind

CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]


class DegreeLevel(StrEnum):
    HIGH_SCHOOL = "high_school"
    ASSOCIATE = "associate"
    BACHELOR = "bachelor"
    MASTER = "master"
    PHD = "phd"


class Skill(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    # Where this skill is shown (a CV line, a project URL). Drafts may only cite skills
    # that have evidence.
    evidence: str | None = None


class CandidateProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_version: int = Field(ge=1)
    wanted_kinds: tuple[OpportunityKind, ...] = (
        OpportunityKind.INTERNSHIP,
        OpportunityKind.SCHOLARSHIP,
    )
    degree_level: DegreeLevel | None = None
    fields_of_study: tuple[str, ...] = ()
    graduation_year: int | None = Field(default=None, ge=1990, le=2100)
    citizenships: tuple[CountryCode, ...] = ()
    # Countries where the candidate may already work without employer sponsorship.
    work_authorized_in: tuple[CountryCode, ...] = ()
    needs_sponsorship: bool | None = None
    # Countries (ISO codes) the candidate would work or study in, including relocation.
    acceptable_countries: tuple[CountryCode, ...] = ()
    remote_ok: bool = True
    skills: tuple[Skill, ...] = ()

    @field_validator("citizenships", "work_authorized_in", "acceptable_countries", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        if isinstance(v, list | tuple):
            return tuple(str(x).strip().upper() for x in v)
        return v


def load_profile(path: Path) -> CandidateProfile:
    with path.open("rb") as fh:
        return CandidateProfile.model_validate(tomllib.load(fh))
