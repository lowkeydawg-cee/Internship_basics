"""Deterministic "manual application checklist" with full provenance.

No model is involved: every line is built from quoted listing evidence or a named
profile field, and each line lists its citation. The checklist is for the candidate to
act on by hand; BackToIt never submits anything.
"""

from __future__ import annotations

import hashlib
import json

from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.matching.eligibility import EligibilityResult

GENERATOR = "deterministic-template"
GENERATOR_VERSION = "checklist-v1"
KIND = "application_checklist"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_checklist(
    o: Opportunity, profile: CandidateProfile | None, eligibility: EligibilityResult | None
) -> dict[str, object]:
    c = o.candidate
    lines: list[str] = []
    citations: list[dict[str, object]] = []

    def cite_claim(label: str, field: str) -> None:
        claim = getattr(c, field)
        if claim.value is None:
            lines.append(f"{label}: not stated on the source; check the official page")
            citations.append({"line": len(lines), "kind": "missing", "field": field})
            return
        lines.append(f"{label}: {claim.value}")
        ev = claim.evidence
        citations.append(
            {
                "line": len(lines),
                "kind": "listing",
                "field": field,
                "source_url": str(ev.source_url),
                "quote": ev.quote,
                "selector": ev.selector,
            }
        )

    cite_claim("Opportunity", "title")
    cite_claim("Organization", "organization")
    cite_claim("Apply on the official page", "apply_url")
    cite_claim("Deadline (as written)", "deadline_text")
    if o.deadline:
        lines.append(f"Deadline (normalized): {o.deadline.isoformat()}")
        citations.append(
            {"line": len(lines), "kind": "derived", "field": "deadline", "from": "deadline_text"}
        )
    if eligibility is not None:
        for f in eligibility.findings:
            lines.append(f"Check eligibility ({f.rule}): {f.detail}")
            citations.append(
                {"line": len(lines), "kind": "listing", "field": "description", "quote": f.quote}
            )
    if profile is not None:
        for field in ("degree_level", "graduation_year", "citizenships", "work_authorized_in"):
            value = getattr(profile, field)
            if value in (None, ()):
                continue
            shown = ", ".join(value) if isinstance(value, tuple) else str(value)
            lines.append(f"Your stated {field.replace('_', ' ')}: {shown}")
            citations.append(
                {
                    "line": len(lines),
                    "kind": "profile",
                    "field": field,
                    "profile_version": profile.profile_version,
                }
            )
    lines.append(
        "BackToIt has not applied or contacted anyone. Submit manually on the official page."
    )
    citations.append({"line": len(lines), "kind": "policy"})

    content = "\n".join(f"{i}. {line}" for i, line in enumerate(lines, start=1))
    input_doc = json.dumps(
        {
            "candidate": c.model_dump(mode="json"),
            "deadline": str(o.deadline),
            "eligibility": eligibility.model_dump(mode="json") if eligibility else None,
            "profile": profile.model_dump(mode="json") if profile else None,
            "generator": GENERATOR_VERSION,
        },
        sort_keys=True,
    )
    input_sha = _sha(input_doc)
    return {
        "id": f"doc:{_sha(o.id + KIND + input_sha)[:24]}",
        "opportunity_id": o.id,
        "kind": KIND,
        "generator": GENERATOR,
        "generator_version": GENERATOR_VERSION,
        "model": None,
        "input_sha256": input_sha,
        "output_sha256": _sha(content),
        "profile_version": profile.profile_version if profile else None,
        "citations_json": json.dumps(citations),
        "content": content,
    }
