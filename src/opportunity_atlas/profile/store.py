"""Write a confirmed candidate profile to TOML (the file stays local and gitignored)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from opportunity_atlas.domain.profile import CandidateProfile


def _s(v: str) -> str:
    return json.dumps(v)  # JSON string escapes are valid TOML basic strings


def to_toml(p: CandidateProfile) -> str:
    out = [
        "# Written by the Opportunity Atlas profile page. Every value was confirmed by you.",
        f"profile_version = {p.profile_version}",
        f"wanted_kinds = [{', '.join(_s(k.value) for k in p.wanted_kinds)}]",
    ]
    if p.degree_level:
        out.append(f"degree_level = {_s(p.degree_level.value)}")
    for name in ("fields_of_study", "citizenships", "work_authorized_in", "acceptable_countries"):
        values = getattr(p, name)
        if values:
            out.append(f"{name} = [{', '.join(_s(v) for v in values)}]")
    if p.graduation_year is not None:
        out.append(f"graduation_year = {p.graduation_year}")
    if p.needs_sponsorship is not None:
        out.append(f"needs_sponsorship = {'true' if p.needs_sponsorship else 'false'}")
    out.append(f"remote_ok = {'true' if p.remote_ok else 'false'}")
    for sk in p.skills:
        out.append("")
        out.append("[[skills]]")
        out.append(f"name = {_s(sk.name)}")
        if sk.evidence:
            out.append(f"evidence = {_s(sk.evidence)}")
    return "\n".join(out) + "\n"


def save_profile(p: CandidateProfile, path: Path) -> None:
    """Atomic write with owner-only permissions (the profile is personal data)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".profile-", suffix=".toml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(to_toml(p))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
