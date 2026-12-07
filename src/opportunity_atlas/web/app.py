"""Offline review page at /review.

Server-rendered HTML, no JavaScript, no external assets, strict CSP. Everything shown
from a listing is untrusted page text and is auto-escaped. The only write is a human
decision; "approve" means "ready for manual external action": nothing is sent anywhere.
"""

from __future__ import annotations

import hmac
import json
import secrets
from collections.abc import Awaitable, Callable
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from jinja2 import Environment, PackageLoader, select_autoescape

from opportunity_atlas.domain.models import Opportunity, ReviewStatus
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
from opportunity_atlas.storage.repository import SQLiteRepository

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


def create_app(db_path: Path | str, csrf_token: str | None = None) -> FastAPI:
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
