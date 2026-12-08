"""Offline review page at /review.

Server-rendered HTML, no JavaScript, no external assets, strict CSP. Everything shown
from a listing is untrusted page text and is auto-escaped. The only write is a human
decision; "approve" means "ready for manual external action": nothing is sent anywhere.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from jinja2 import Environment, PackageLoader, select_autoescape

from opportunity_atlas.config import Settings
from opportunity_atlas.documents.textract import ExtractionError, extract_text
from opportunity_atlas.domain.models import Opportunity, ReviewStatus
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel, Skill, load_profile
from opportunity_atlas.matching.crosscheck import CrossCheckResult
from opportunity_atlas.matching.eligibility import EligibilityResult
from opportunity_atlas.matching.rwanda import (
    DEFAULT_FEED,
    LABELS,
    RelevanceDecision,
    RwandaRelevance,
)
from opportunity_atlas.matching.score import ScoreResult
from opportunity_atlas.matching.verification import VerificationResult
from opportunity_atlas.net.urls import UnsafeUrlError, canonicalize_url
from opportunity_atlas.pipeline.derive import refresh_derived
from opportunity_atlas.profile.cv_reader import suggest_profile
from opportunity_atlas.profile.store import save_profile
from opportunity_atlas.sources import load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

MAX_CV_BYTES = 2 * 1024 * 1024
_CODES = re.compile(r"^[A-Z]{2}$")

CSP = (
    "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
ACTIONS = {"approve", "reject", "mark_uncertain"}
MAX_NOTE = 2000


def _safe_link(url: str | None) -> str | None:
    """Return a canonical http(s) URL to render as a link, or None to render as text."""
    if not url:
        return None
    try:
        return canonicalize_url(url)
    except UnsafeUrlError:
        return None


def _load(model: Any, raw: str | None) -> Any:
    return model.model_validate_json(raw) if raw else None


def view_model(o: Opportunity) -> dict[str, Any]:
    relevance: RelevanceDecision | None = _load(RelevanceDecision, o.relevance_json)
    cross: CrossCheckResult | None = _load(CrossCheckResult, o.cross_check_json)
    ver: VerificationResult | None = _load(VerificationResult, o.verification_json)
    sc: ScoreResult | None = _load(ScoreResult, o.score_json)
    elig: EligibilityResult | None = _load(EligibilityResult, o.eligibility_json)
    if o.closed_at is not None:
        badge = "closed"
    elif o.status in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED, ReviewStatus.APPROVED):
        badge = o.status.value
    elif (
        ver is not None and ver.state.value == "verified" and o.status is ReviewStatus.NEEDS_REVIEW
    ):
        badge = "verified"
    else:
        badge = (
            "uncertain"
            if o.status is ReviewStatus.UNCERTAIN or o.cross_check_required
            else o.status.value
        )
    return {
        "o": o,
        "c": o.candidate,
        "badge": badge,
        "relevance": relevance,
        "relevance_label": LABELS[relevance.category] if relevance else "Not decided",
        "cross": cross,
        "ver": ver,
        "score": sc,
        "elig": elig,
        "apply_link": _safe_link(o.candidate.apply_url.value),
        "is_primary": cross is None or cross.primary_id in (None, o.id),
    }


def _snapshot(o: Opportunity, documents: list[dict[str, object]]) -> str:
    return json.dumps(
        {"opportunity": o.model_dump(mode="json"), "documents": documents},
        sort_keys=True,
        default=str,
    )


def _codes(raw: str) -> tuple[str, ...]:
    out = []
    for part in re.split(r"[,\s;]+", raw.upper()):
        if part:
            if not _CODES.match(part):
                raise ValueError(f"{part!r} is not a two-letter country code")
            out.append(part)
    return tuple(dict.fromkeys(out))


def _words(raw: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(w.strip() for w in raw.split(",") if w.strip()))


def verification_level(v: dict[str, Any]) -> tuple[str, int, int]:
    """high = verified against official sources; medium = official but unconfirmed or
    cross-check pending; low = discovery lead, security findings or sources disagree."""
    ver = v["ver"]
    checks = list(ver.checks) if ver else []
    passed = sum(1 for c in checks if c.passed)
    if ver is None:
        return "low", 0, 0
    if ver.state.value == "verified":
        return "high", passed, len(checks)
    failed = {c.name for c in checks if c.passed is False}
    if failed & {"source_authoritative", "no_security_findings", "apply_url_official"} or (
        ver.state.value == "cross_check_required"
    ):
        return "low", passed, len(checks)
    return "medium", passed, len(checks)


def create_app(
    db_path: Path | str, csrf_token: str | None = None, settings: Settings | None = None
) -> FastAPI:
    token = csrf_token or secrets.token_urlsafe(32)
    env = Environment(
        loader=PackageLoader("opportunity_atlas.web", "templates"),
        autoescape=select_autoescape(default=True, default_for_string=True),
    )
    env.globals["LABELS"] = LABELS
    app = FastAPI(title="Opportunity Atlas review", docs_url=None, redoc_url=None, openapi_url=None)

    def repo() -> SQLiteRepository:
        return SQLiteRepository(db_path)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def root() -> RedirectResponse:
        return RedirectResponse("/review", status_code=307)

    @app.get("/review/static.css")
    def css() -> PlainTextResponse:
        text = resources.files("opportunity_atlas.web").joinpath("static.css").read_text("utf-8")
        return PlainTextResponse(text, media_type="text/css")

    @app.get("/review", response_class=HTMLResponse)
    def review_list(scope: str = "rwanda", show: str = "primary") -> HTMLResponse:
        r = repo()
        try:
            rows = [view_model(o) for o in r.list_opportunities()]
        finally:
            r.close()
        if scope != "all":
            rows = [v for v in rows if v["relevance"] and v["relevance"].category in DEFAULT_FEED]
        hidden_dupes = sum(1 for v in rows if not v["is_primary"])
        if show != "all":
            rows = [v for v in rows if v["is_primary"]]
        rows.sort(key=lambda v: (-(v["score"].total if v["score"] else -1), v["o"].title))
        counts: dict[str, int] = {}
        for v in rows:
            counts[v["badge"]] = counts.get(v["badge"], 0) + 1
        html = env.get_template("list.html").render(
            rows=rows,
            scope=scope,
            show=show,
            counts=counts,
            hidden_dupes=hidden_dupes,
            general=RwandaRelevance.GENERAL_INTERNATIONAL,
        )
        return HTMLResponse(html)

    @app.get("/review/{opportunity_id}", response_class=HTMLResponse)
    def review_detail(opportunity_id: str, error: str | None = None) -> HTMLResponse:
        r = repo()
        try:
            o = r.get(opportunity_id)
            if o is None:
                raise HTTPException(status_code=404, detail="not found")
            docs = r.list_documents(o.id)
            reviews = r.list_reviews(o.id)
            related = []
            v = view_model(o)
            if v["cross"]:
                for oid in v["cross"].compared_with:
                    other = r.get(oid)
                    if other:
                        related.append(view_model(other))
        finally:
            r.close()
        for d in docs:
            d["citations"] = json.loads(str(d["citations_json"]))
        html = env.get_template("detail.html").render(
            v=v,
            docs=docs,
            reviews=reviews,
            related=related,
            csrf=token,
            error=error if error in _ERRORS else None,
            errors=_ERRORS,
        )
        return HTMLResponse(html)

    cfg = settings or Settings.from_env()

    def current_profile() -> CandidateProfile | None:
        try:
            return load_profile(cfg.profile_file) if cfg.profile_file.exists() else None
        except (OSError, ValueError):
            return None

    def render_profile(**extra: Any) -> HTMLResponse:
        html = env.get_template("profile.html").render(
            p=current_profile(),
            csrf=token,
            degree_levels=[d.value for d in DegreeLevel],
            suggestions=extra.pop("suggestions", []),
            **extra,
        )
        return HTMLResponse(html)

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(saved: str | None = None) -> HTMLResponse:
        return render_profile(saved=saved == "1")

    @app.post("/profile/cv", response_class=HTMLResponse)
    async def read_cv(
        csrf: Annotated[str, Form()], cv: Annotated[UploadFile, File()]
    ) -> HTMLResponse:
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        data = await cv.read(MAX_CV_BYTES + 1)
        await cv.close()
        if len(data) > MAX_CV_BYTES:
            return render_profile(error="That file is larger than 2 MB.")
        if not data:
            return render_profile(error="Choose a CV file first.")
        try:
            doc = extract_text(data)
        except ExtractionError as exc:
            return render_profile(error=f"Could not read that file: {exc}.")
        # The CV text lives only in this request; it is never written to disk or logged.
        return render_profile(cv=doc, suggestions=suggest_profile(doc.text))

    @app.post("/profile/save")
    async def save(request: Request) -> Response:
        form = await request.form()

        def one(name: str) -> str:
            v = form.get(name)
            return v.strip()[:500] if isinstance(v, str) else ""

        def many(name: str) -> list[str]:
            return [v[:500] for v in form.getlist(name) if isinstance(v, str)]

        if not hmac.compare_digest(one("csrf"), token):
            raise HTTPException(status_code=403, detail="invalid form token")
        old = current_profile()
        try:
            citizenships = _codes(", ".join([one("citizenships"), *many("use_citizenships")]))
            degree = (many("use_degree_level") or [one("degree_level")])[0]
            fields = _words(", ".join([one("fields_of_study"), *many("use_fields_of_study")]))
            year_raw = (many("use_graduation_year") or [one("graduation_year")])[0]
            sponsorship = {"yes": True, "no": False}.get(one("needs_sponsorship"))
            skills: dict[str, Skill] = {}
            for sk in old.skills if old else ():
                if sk.name in many("keep_skill"):
                    skills[sk.name.lower()] = sk
            for item in many("use_skills"):
                name, _, evidence = item.partition("|")
                if name.strip():
                    skills.setdefault(
                        name.strip().lower(), Skill(name=name.strip(), evidence=evidence or None)
                    )
            for name in _words(one("extra_skills")):
                skills.setdefault(name.lower(), Skill(name=name, evidence="typed by you"))
            profile = CandidateProfile(
                profile_version=(old.profile_version + 1) if old else 1,
                wanted_kinds=old.wanted_kinds
                if old
                else CandidateProfile.model_fields["wanted_kinds"].default,
                degree_level=DegreeLevel(degree) if degree else None,
                fields_of_study=fields,
                graduation_year=int(year_raw) if year_raw else None,
                citizenships=citizenships,
                work_authorized_in=_codes(one("work_authorized_in")),
                needs_sponsorship=sponsorship,
                acceptable_countries=_codes(one("acceptable_countries")),
                remote_ok=old.remote_ok if old else True,
                skills=tuple(skills.values()),
            )
        except ValueError as exc:
            return render_profile(error=f"Not saved: {exc}")
        save_profile(profile, cfg.profile_file)
        r = repo()
        try:
            sources = load_registry(cfg.sources_file) if cfg.sources_file.exists() else {}
            refresh_derived(r, sources, profile, datetime.now(UTC).date())
        finally:
            r.close()
        return RedirectResponse("/profile?saved=1", status_code=303)

    @app.get("/results", response_class=HTMLResponse)
    def results(show: str = "open") -> HTMLResponse:
        r = repo()
        try:
            views = [view_model(o) for o in r.list_opportunities()]
        finally:
            r.close()
        today = datetime.now(UTC).date()
        rows: list[dict[str, Any]] = []
        levels: dict[str, int] = {}
        for v in views:
            if not (v["relevance"] and v["relevance"].category in DEFAULT_FEED):
                continue
            if not v["is_primary"]:
                continue
            if show != "all" and v["badge"] in ("rejected", "expired", "closed"):
                continue
            level, passed, total = verification_level(v)
            levels[level] = levels.get(level, 0) + 1
            deadline = v["o"].deadline
            rows.append(
                {
                    "v": v,
                    "level": level,
                    "passed": passed,
                    "total": total,
                    "days": (deadline - today).days if deadline else None,
                }
            )
        rows.sort(
            key=lambda x: (-(x["v"]["score"].total if x["v"]["score"] else -1), x["v"]["o"].title)
        )
        html = env.get_template("results.html").render(
            rows=rows, levels=levels, show=show, profile=current_profile()
        )
        return HTMLResponse(html)

    @app.post("/review/{opportunity_id}/decision")
    def decide(
        opportunity_id: str,
        action: str = Form(...),
        actor: str = Form(...),
        csrf: str = Form(...),
        note: str = Form(""),
        acknowledge: str = Form(""),
    ) -> RedirectResponse:
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        if action not in ACTIONS:
            raise HTTPException(status_code=400, detail="unknown action")
        actor = actor.strip()[:80]
        if not actor:
            raise HTTPException(status_code=400, detail="actor required")
        r = repo()
        try:
            o = r.get(opportunity_id)
            if o is None:
                raise HTTPException(status_code=404, detail="not found")
            needs_ack = o.cross_check_required or o.status is ReviewStatus.UNCERTAIN
            if action == "approve" and needs_ack and acknowledge != "yes":
                return RedirectResponse(f"/review/{opportunity_id}?error=ack", status_code=303)
            snapshot = _snapshot(o, r.list_documents(o.id))
            try:
                r.record_review(o.id, action, actor, note[:MAX_NOTE] or None, snapshot)
            except ValueError:
                return RedirectResponse(f"/review/{opportunity_id}?error=refused", status_code=303)
        finally:
            r.close()
        return RedirectResponse(f"/review/{opportunity_id}", status_code=303)

    return app


_ERRORS = {
    "ack": "This listing is uncertain or its official sources disagree. Tick the box to "
    "confirm you have checked the official page yourself before marking it ready.",
    "refused": "That decision was refused: rejected, expired and closed listings cannot "
    "be marked ready.",
}
