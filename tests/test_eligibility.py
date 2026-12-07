import pytest
from pydantic import HttpUrl

from opportunity_atlas.domain.models import (
    Claim,
    Evidence,
    ListingCandidate,
    OpportunityKind,
)
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel
from opportunity_atlas.matching.eligibility import Eligibility, check

URL = "https://example.edu/x"


def c(v: str | None) -> Claim:
    if v is None:
        return Claim(value=None, evidence=Evidence.absent(URL))
    return Claim(value=v, evidence=Evidence.model_validate({"source_url": URL, "quote": v}))


def cand(
    desc: str = "", location: str | None = None, kind: OpportunityKind = OpportunityKind.INTERNSHIP
) -> ListingCandidate:
    return ListingCandidate(
        source_id="s",
        source_url=HttpUrl(URL),
        title=c("Intern"),
        organization=c("Org"),
        apply_url=c(None),
        deadline_text=c(None),
        location=c(location),
        description=c(desc or None),
        kind=kind,
    )


INTL = CandidateProfile(
    profile_version=3,
    degree_level=DegreeLevel.BACHELOR,
    graduation_year=2028,
    citizenships=("RW",),
    work_authorized_in=("RW",),
    needs_sponsorship=True,
    acceptable_countries=("RW", "US", "KE"),
    remote_ok=True,
)
BLANK = CandidateProfile(profile_version=1)


def outcome(desc: str = "", p: CandidateProfile = INTL, **kw: object) -> Eligibility:
    return check(cand(desc, **kw), p).outcome  # type: ignore[arg-type]


def test_clean_listing_has_no_blocker() -> None:
    r = check(cand("A great internship."), INTL)
    assert r.outcome is Eligibility.NO_BLOCKER_FOUND
    assert r.profile_version == 3


@pytest.mark.parametrize(
    "text",
    [
        "We are unable to provide visa sponsorship.",
        "This role does not offer sponsorship.",
        "Candidates must work without current or future visa sponsorship.",
        "We will not sponsor work visas.",
    ],
)
def test_no_sponsorship_blocks_when_needed(text: str) -> None:
    r = check(cand(text), INTL)
    assert r.outcome is Eligibility.BLOCKED
    assert r.findings[0].rule == "sponsorship"
    assert r.findings[0].quote


def test_no_sponsorship_fine_when_not_needed() -> None:
    p = INTL.model_copy(update={"needs_sponsorship": False})
    assert outcome("We are unable to provide visa sponsorship.", p) is Eligibility.NO_BLOCKER_FOUND


def test_no_sponsorship_unclear_when_profile_silent() -> None:
    assert outcome("We do not provide sponsorship.", BLANK) is Eligibility.UNCLEAR


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("You must be authorized to work in the United States.", Eligibility.BLOCKED),
        ("Must be legally authorised to work in the UK.", Eligibility.BLOCKED),
        ("Must be authorized to work in Rwanda.", Eligibility.NO_BLOCKER_FOUND),
    ],
)
def test_work_authorization(text: str, expected: Eligibility) -> None:
    assert outcome(text) is expected


@pytest.mark.parametrize(
    "text", ["Must be a U.S. citizen.", "US citizens only.", "UK citizenship required."]
)
def test_citizenship(text: str) -> None:
    assert outcome(text) is Eligibility.BLOCKED
    assert outcome(text, BLANK) is Eligibility.UNCLEAR


def test_citizenship_held_is_fine() -> None:
    assert outcome("Must be a Rwanda citizen.") is Eligibility.NO_BLOCKER_FOUND


def test_country_restriction() -> None:
    assert outcome("Open only to students from Kenya.") is Eligibility.BLOCKED
    assert outcome("Open to applicants from Rwanda.") is Eligibility.NO_BLOCKER_FOUND


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Expected graduation between 2027 and 2028.", Eligibility.NO_BLOCKER_FOUND),
        ("Graduating in 2026.", Eligibility.BLOCKED),
        ("Must graduate between December 2029 and June 2030.", Eligibility.BLOCKED),
    ],
)
def test_graduation_window(text: str, expected: Eligibility) -> None:
    assert outcome(text) is expected


def test_graduation_unclear_without_profile_year() -> None:
    assert outcome("Graduating in 2027.", BLANK) is Eligibility.UNCLEAR


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PhD students only.", Eligibility.BLOCKED),
        ("Undergraduate students only.", Eligibility.NO_BLOCKER_FOUND),
        ("Must be currently enrolled in a master's program.", Eligibility.BLOCKED),
    ],
)
def test_degree(text: str, expected: Eligibility) -> None:
    assert outcome(text) is expected


def test_unwanted_kind_blocked() -> None:
    p = INTL.model_copy(update={"wanted_kinds": (OpportunityKind.INTERNSHIP,)})
    assert outcome("", p, kind=OpportunityKind.SCHOLARSHIP) is Eligibility.BLOCKED


def test_location_outside_acceptable_is_unclear_not_blocked() -> None:
    assert outcome(location="Berlin, Germany") is Eligibility.UNCLEAR
    assert outcome(location="Nairobi, Kenya") is Eligibility.NO_BLOCKER_FOUND


def test_us_substring_does_not_match_location() -> None:
    assert outcome(location="Austin, Texas, Canada") is Eligibility.UNCLEAR  # CA, not US


def test_remote_blocked_when_not_wanted() -> None:
    p = INTL.model_copy(update={"remote_ok": False, "acceptable_countries": ()})
    assert outcome(location="Remote", p=p) is Eligibility.BLOCKED


def test_blocked_beats_unclear() -> None:
    r = check(
        cand("US citizens only. Graduating in 2027."),
        BLANK.model_copy(update={"citizenships": ("RW",)}),
    )
    assert r.outcome is Eligibility.BLOCKED
    assert {f.rule for f in r.findings} == {"citizenship", "graduation"}


def test_profile_rejects_bad_country_codes() -> None:
    with pytest.raises(ValueError, match="pattern"):
        CandidateProfile(profile_version=1, citizenships=("Rwanda",))


def test_profile_codes_uppercased() -> None:
    assert CandidateProfile(profile_version=1, citizenships=("rw",)).citizenships == ("RW",)
