import pytest
from pydantic import ValidationError

from opportunity_atlas.domain.models import Claim, Evidence

URL = "https://example.edu/x"


def test_evidence_requires_pointer_or_missing() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate({"source_url": URL})


def test_evidence_cannot_be_both_present_and_missing() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate({"source_url": URL, "quote": "x", "missing": True})


def test_claim_with_value_needs_real_evidence() -> None:
    with pytest.raises(ValidationError):
        Claim(value="Deadline 1 May", evidence=Evidence.absent(URL))


def test_claim_missing_value_is_allowed_with_missing_evidence() -> None:
    c = Claim(value=None, evidence=Evidence.absent(URL))
    assert c.evidence.missing


def test_evidence_rejects_non_http_url() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate({"source_url": "javascript:alert(1)", "quote": "x"})
