"""Offline review page at /review.

Server-rendered HTML, no JavaScript, no external assets, strict CSP. Everything shown
from a listing is untrusted page text and is auto-escaped. The only write is a human
decision; "approve" means "ready for manual external action": nothing is sent anywhere.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from jinja2 import Environment, PackageLoader, select_autoescape

from opportunity_atlas.alerts import calendar, compute_alerts, worth_tracking
from opportunity_atlas.applications import FOLLOW_UP_AFTER_DAYS, STATUS_LABELS, STATUSES
from opportunity_atlas.applications import GROUPS as APP_GROUPS
from opportunity_atlas.config import Settings
from opportunity_atlas.cv.confirm import build_profile, defaults_from
from opportunity_atlas.cv.extract import ALLOWED_SUFFIXES, MAX_CV_BYTES, cv_text
from opportunity_atlas.cv.reader import CvReading, read_cv
from opportunity_atlas.documents.pack import letter_nudges, pack_for
from opportunity_atlas.documents.requirements import CATALOG
from opportunity_atlas.domain.models import Opportunity, ReviewStatus, Source
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.drafts import GAP, build_draft, gmail_compose_url, mailto_url
from opportunity_atlas.mail.reader import KIND_LABELS
from opportunity_atlas.matching.crosscheck import CrossCheckResult
from opportunity_atlas.matching.cv_match import MatchResult, match_all
from opportunity_atlas.matching.eligibility import EligibilityResult
from opportunity_atlas.matching.opportunity_type import TYPE_HELP, TYPE_LABELS, classify
from opportunity_atlas.matching.outcomes import (
    DIMENSIONS,
    MIN_SENT_GROUP,
    MIN_SENT_TOTAL,
    learn,
)
from opportunity_atlas.matching.rwanda import (
    DEFAULT_FEED,
    LABELS,
    RelevanceDecision,
    RwandaRelevance,
)
from opportunity_atlas.matching.score import ScoreResult
from opportunity_atlas.matching.skills_gap import skills_report
from opportunity_atlas.matching.verification import VerificationResult
from opportunity_atlas.net.urls import UnsafeUrlError, canonicalize_url
from opportunity_atlas.notify import (
    DEFAULT_SERVER,
    PhoneAlertError,
    Poster,
    http_poster,
    new_topic,
    push_alerts,
    send,
    welcome_message,
)
from opportunity_atlas.observability import get_logger
from opportunity_atlas.sources import is_demo, load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

FONTS = frozenset(
    {
        "IBMPlexMono-Regular.woff2",
        "IBMPlexMono-Medium.woff2",
        "IBMPlexMono-SemiBold.woff2",
        "Manrope-Variable.woff2",
    }
)

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
ACTIONS = {"approve", "reject", "mark_uncertain"}
MAX_NOTE = 2000


REQUIREMENT_KEYS = frozenset(k for k, _, _ in CATALOG)
REC_STATUSES = {
    "to_ask": "To ask",
    "asked": "Asked",
    "promised": "Said yes",
    "sent": "Letter sent",
    "declined": "Declined",
}
EMAIL_ONLY = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _safe_link(url: str | None) -> str | None:
    """Return a canonical http(s) URL to render as a link, or None to render as text."""
    if not url:
        return None
    try:
        return canonicalize_url(url)
    except UnsafeUrlError:
        return None


_HOME_PATHS = {"", "/", "/index.html", "/index.htm", "/index.php", "/home"}


def _site(host: str) -> str:
    return ".".join(host.lower().split(".")[-2:])


def apply_target(c: Any) -> tuple[str | None, bool]:
    """Where the Apply button goes: (url, direct).

    direct is True when the listing's own link points at this opportunity. A bare
    home page (no path, no query) on another site, or an index page, says nothing
    about this listing and may not even load (the national internship call linked
    to rdb.rw's home page). Then the button opens the official call the listing was
    read from instead, and says so.
    """
    link = _safe_link(c.apply_url.value)
    source = _safe_link(str(c.source_url))
    if link:
        u, s = urlsplit(link), urlsplit(source or "")
        homepage = u.path in _HOME_PATHS and not u.query
        index_page = u.path.lower().startswith("/index.")
        if not ((homepage and _site(u.netloc) != _site(s.netloc)) or index_page):
            return link, True
    return source, False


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
        "kind": classify(o.candidate),
    }


def _snapshot(o: Opportunity, documents: list[dict[str, object]]) -> str:
    return json.dumps(
        {"opportunity": o.model_dump(mode="json"), "documents": documents},
        sort_keys=True,
        default=str,
    )


# A gap this long between two dashboard views starts a new "visit".
VISIT_GAP = timedelta(minutes=30)
# Real listings older than this are flagged as stale on the dashboard.
STALE_AFTER = timedelta(hours=36)


def create_app(
    db_path: Path | str,
    csrf_token: str | None = None,
    show_demo: bool = False,
    *,
    phone_poster: Poster | None = None,
    push_every_seconds: float | None = None,
) -> FastAPI:
    """The local web app.

    ``show_demo`` makes the fictional demo sources visible by default (``?demo=1``
    shows them for one view, ``?demo=0`` hides them). ``push_every_seconds`` makes the
    running server send new phone alerts on its own (``backtoit serve`` uses one hour);
    phone alerts stay off until the student turns them on in the dashboard.
    ``phone_poster`` replaces the HTTP call in tests.
    """
    token = csrf_token or secrets.token_urlsafe(32)
    post = phone_poster or http_poster()

    def demo_on(demo: str | None) -> bool:
        return show_demo if demo is None else demo == "1"

    def keep(source_id: str, demo: bool) -> bool:
        return demo or not is_demo(source_id)

    env = Environment(
        loader=PackageLoader("opportunity_atlas.web", "templates"),
        autoescape=select_autoescape(default=True, default_for_string=True),
    )
    env.globals["LABELS"] = LABELS
    env.globals["TYPE_HELP"] = TYPE_HELP
    env.globals["TYPE_LABELS"] = {t.value: label for t, label in TYPE_LABELS.items()}
    env.globals["TYPE_HELP_BY_VALUE"] = {t.value: text for t, text in TYPE_HELP.items()}
    app = FastAPI(title="BackToIt review", docs_url=None, redoc_url=None, openapi_url=None)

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
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _registry() -> dict[str, Source]:
        try:
            return load_registry(Settings.from_env().sources_file, strict=False)
        except (OSError, ValueError):
            return {}

    @app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        """Front page: what BackToIt is, what closes next, and where it reads from."""
        r = repo()
        try:
            opps = [o for o in r.list_opportunities() if keep(o.source_id, show_demo)]
            health = {h.source_id: h for h in r.latest_health() if keep(h.source_id, show_demo)}
        finally:
            r.close()
        today = as_of(opps)
        board = []
        for v in (view_model(o) for o in opps):
            o = v["o"]
            rel = v["relevance"]
            if (
                o.deadline is None
                or o.deadline < today
                or v["badge"] in ("rejected", "expired", "closed")
                or not v["is_primary"]
                or rel is None
                or rel.category not in DEFAULT_FEED
            ):
                continue
            board.append({**v, "days": (o.deadline - today).days})
        board.sort(key=lambda v: (v["days"], v["o"].title))
        registry = _registry()
        real = [src for src in registry.values() if not is_demo(src.id)]
        open_count = sum(
            1
            for o in opps
            if o.closed_at is None
            and o.status not in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED)
            and (o.deadline is None or o.deadline >= today)
        )
        last_read = max((h.retrieved_at for h in health.values()), default=None)
        html = env.get_template("home.html").render(
            nav="home",
            board=board[:5],
            sources=real,
            health=health,
            source_count=len(real),
            official_count=sum(1 for src in real if src.role.value != "discovery_lead"),
            open_count=open_count,
            last_read=last_read,
            today=today,
        )
        return HTMLResponse(html)

    @app.get("/how-it-works", response_class=HTMLResponse)
    def how_it_works() -> HTMLResponse:
        source_count = sum(1 for sid in _registry() if not is_demo(sid))
        html = env.get_template("how.html").render(nav="how", source_count=source_count or 15)
        return HTMLResponse(html)

    @app.get("/results")
    @app.get("/profile")
    def old_dashboard_links() -> RedirectResponse:
        # Earlier pages, now part of the single CV dashboard.
        return RedirectResponse("/dashboard", status_code=307)

    @app.get("/dashboard/app.js")
    def dashboard_js() -> PlainTextResponse:
        # Same-origin script only: no inline code, no eval, no third-party libraries.
        text = resources.files("opportunity_atlas.web").joinpath("dashboard.js").read_text("utf-8")
        return PlainTextResponse(text, media_type="text/javascript")

    @app.get("/theme.js")
    def theme_js() -> PlainTextResponse:
        # The look and light/dark switch; same-origin, loaded in <head> to avoid a flash.
        text = resources.files("opportunity_atlas.web").joinpath("theme.js").read_text("utf-8")
        return PlainTextResponse(text, media_type="text/javascript")

    @app.get("/fonts/{name}")
    def font(name: str) -> Response:
        # Bundled open-licence fonts (SIL OFL), served from this app; no font CDN.
        if name not in FONTS:
            raise HTTPException(status_code=404)
        data = resources.files("opportunity_atlas.web").joinpath("fonts", name).read_bytes()
        return Response(data, media_type="font/woff2")

    @app.get("/review/static.css")
    def css() -> PlainTextResponse:
        text = resources.files("opportunity_atlas.web").joinpath("static.css").read_text("utf-8")
        return PlainTextResponse(text, media_type="text/css")

    @app.get("/review", response_class=HTMLResponse)
    def review_list(
        scope: str = "rwanda", show: str = "primary", demo: str | None = None
    ) -> HTMLResponse:
        with_demo = demo_on(demo)
        r = repo()
        try:
            all_opps = r.list_opportunities()
            rows = [view_model(o) for o in all_opps if keep(o.source_id, with_demo)]
            health = [h for h in r.latest_health() if keep(h.source_id, with_demo)]
        finally:
            r.close()
        demo_hidden = 0 if with_demo else sum(1 for o in all_opps if is_demo(o.source_id))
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
            nav="review",
            rows=rows,
            scope=scope,
            show=show,
            counts=counts,
            hidden_dupes=hidden_dupes,
            general=RwandaRelevance.GENERAL_INTERNATIONAL,
            health=health,
            demo_shown=with_demo,
            demo_hidden=demo_hidden,
            page_path="/review",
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

    # The last upload or form problem, shown on the next dashboard view (one local user).
    last_error = [""]

    def as_of(opps: list[Opportunity]) -> date:
        """The date the listings were last derived for (the demo is pinned to its own)."""
        dates = [o.derived_as_of for o in opps if o.derived_as_of]
        return max(dates) if dates else datetime.now(UTC).date()

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(
        show: str = "open", scope: str = "rwanda", msg: str | None = None, demo: str | None = None
    ) -> HTMLResponse:
        """Every part on one page: CV, alerts and matches."""
        return _dashboard("all", show, scope, msg, demo)

    @app.get("/cv", response_class=HTMLResponse)
    def cv_screen(msg: str | None = None, demo: str | None = None) -> HTMLResponse:
        return _dashboard("cv", "open", "rwanda", msg, demo)

    @app.get("/matches", response_class=HTMLResponse)
    def matches_screen(
        show: str = "open", scope: str = "rwanda", msg: str | None = None, demo: str | None = None
    ) -> HTMLResponse:
        return _dashboard("matches", show, scope, msg, demo)

    @app.get("/alerts", response_class=HTMLResponse)
    def alerts_screen(msg: str | None = None, demo: str | None = None) -> HTMLResponse:
        return _dashboard("alerts", "open", "rwanda", msg, demo)

    def _dashboard(
        view: str, show: str, scope: str, msg: str | None, demo: str | None
    ) -> HTMLResponse:
        with_demo = demo_on(demo)
        now = datetime.now(UTC)
        r = repo()
        try:
            cv = r.latest_cv()
            all_opps = r.list_opportunities()
            first_seen = r.first_seen_times()
            runs = r.last_runs()
            health = {h.source_id: h for h in r.latest_health()}
            # "New since your last visit": a visit ends after VISIT_GAP without a view,
            # so reloading the page does not clear the new marks.
            last = r.get_state("dashboard_last_view")
            previous = r.get_state("dashboard_previous_visit")
            if last is not None and now - datetime.fromisoformat(last) > VISIT_GAP:
                previous = last
                r.set_state("dashboard_previous_visit", last)
            r.set_state("dashboard_last_view", now.isoformat())
            marks = r.alert_marks()
            phone = r.phone_settings()
            pushed = r.alert_pushes()
            my_apps = r.applications()
        finally:
            r.close()
        opps = [o for o in all_opps if keep(o.source_id, with_demo)]
        apply_links = {o.id: apply_target(o.candidate) for o in opps}
        demo_hidden = len(all_opps) - len(opps)
        since = datetime.fromisoformat(previous) if previous else None
        new_ids = {
            o.id
            for o in opps
            if since is not None and o.id in first_seen and first_seen[o.id] > since
        }
        checked = sorted(
            (
                {
                    "source_id": sid,
                    "started_at": run["started_at"],
                    "status": run["status"],
                    "health": health[sid].state.value if sid in health else None,
                }
                for sid, run in runs.items()
                if keep(sid, with_demo)
            ),
            key=lambda c: str(c["source_id"]),
        )
        real_times = [run["started_at"] for sid, run in runs.items() if not is_demo(sid)]
        newest = max(real_times) if real_times else None  # type: ignore[type-var]
        stale_days = (
            (now - newest).days
            if isinstance(newest, datetime) and now - newest > STALE_AFTER
            else None
        )
        reading = CvReading.model_validate_json(str(cv["reading_json"])) if cv else None
        profile = (
            CandidateProfile.model_validate_json(str(cv["confirmed_profile_json"]))
            if cv and cv.get("confirmed_profile_json")
            else None
        )
        lessons = learn(my_apps, {o.id: o for o in all_opps})
        results = match_all(opps, profile, as_of(opps), lessons) if profile else []
        alerts = compute_alerts(results, marks)
        by_opp = {o.id: o for o in opps}
        skills = (
            skills_report(
                [by_opp[x.opportunity_id] for x in results if x.open and x.in_default_feed],
                profile,
            )
            if profile
            else None
        )
        summary = {
            "open": sum(1 for x in results if x.open and x.in_default_feed),
            "verified": sum(1 for x in results if x.open and x.verification.level == "verified"),
            "conflict": sum(1 for x in results if x.verification.level == "conflict"),
            "blocked": sum(1 for x in results if x.eligibility.outcome.value == "blocked"),
            "closed": sum(1 for x in results if not x.open),
        }
        # Every result is rendered so the page can filter without reloading; the ones
        # outside the chosen view start hidden (and stay hidden without JavaScript).
        visible = {
            x.opportunity_id
            for x in results
            if (scope == "all" or x.in_default_feed) and (show == "all" or x.open)
        }
        radar = sorted(
            (x for x in results if x.open and x.days_left is not None and x.days_left >= 0),
            key=lambda x: (x.days_left, x.title),
        )[:8]
        html = env.get_template("dashboard.html").render(
            nav="dashboard" if view == "all" else view,
            view=view,
            my_apps=my_apps,
            apply_links=apply_links,
            today=now.date(),
            cv=cv,
            reading=reading,
            defaults=defaults_from(reading) if reading else None,
            profile=profile,
            results=results,
            skills=skills,
            visible=visible,
            shown_count=len(visible),
            radar=radar,
            alerts=alerts,
            phone=phone,
            pushed=pushed,
            tracked=sum(
                1 for x in results if worth_tracking(x) and x.deadline and (x.days_left or 0) >= 0
            ),
            total=len(results),
            summary=summary,
            show=show,
            scope=scope,
            as_of=as_of(opps),
            csrf=token,
            msg=(
                f"{_DASH_MESSAGES[msg]} {last_error[0]}".strip()
                if msg in ("upload_failed", "profile_invalid")
                else _DASH_MESSAGES.get(msg or "")
            ),
            msg_key=msg,
            accept=",".join(ALLOWED_SUFFIXES),
            max_mb=MAX_CV_BYTES // 1_000_000,
            new_ids=new_ids,
            since=since,
            checked=checked,
            newest_check=newest,
            stale_days=stale_days,
            demo_shown=with_demo,
            demo_hidden=demo_hidden,
            page_path="/dashboard" if view == "all" else f"/{view}",
        )
        return HTMLResponse(html)

    @app.post("/dashboard/cv")
    async def upload_cv(
        file: Annotated[UploadFile, File()], csrf: Annotated[str, Form()]
    ) -> RedirectResponse:
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        data = await file.read(MAX_CV_BYTES + 1)
        extracted = cv_text(file.filename or "", data)
        if extracted.error or extracted.text is None:
            last_error[0] = extracted.error or "the CV could not be read"
            return RedirectResponse("/cv?msg=upload_failed", status_code=303)
        reading = read_cv(extracted.text)
        r = repo()
        try:
            r.save_cv(
                {
                    "id": str(uuid.uuid4()),
                    "filename": (file.filename or "cv")[-120:],
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size_bytes": len(data),
                    "text": extracted.text,
                    "reading_json": reading.model_dump_json(),
                }
            )
        finally:
            r.close()
        return RedirectResponse("/cv?msg=uploaded#read", status_code=303)

    @app.post("/dashboard/profile")
    async def confirm_profile(request: Request) -> RedirectResponse:
        form = await request.form()
        if not hmac.compare_digest(str(form.get("csrf", "")), token):
            raise HTTPException(status_code=403, detail="invalid form token")
        values: dict[str, str | list[str]] = {
            k: [str(v) for v in form.getlist(k)] for k in ("skill", "wanted_kinds")
        }
        for k in (
            "degree_level", "fields_of_study", "graduation_year", "citizenships",
            "work_authorized_in", "needs_sponsorship", "acceptable_countries", "remote_ok",
            "extra_skills",
        ):  # fmt: skip
            values[k] = str(form.get(k, ""))[:500]
        r = repo()
        try:
            cv = r.latest_cv()
            if cv is None:
                return RedirectResponse("/cv?msg=no_cv", status_code=303)
            reading = CvReading.model_validate_json(str(cv["reading_json"]))
            profile, problem = build_profile(values, reading)
            if profile is None:
                last_error[0] = problem or "invalid value"
                return RedirectResponse("/cv?msg=profile_invalid#read", status_code=303)
            r.confirm_cv_profile(str(cv["id"]), profile.model_dump_json())
        finally:
            r.close()
        return RedirectResponse("/matches?msg=confirmed#results", status_code=303)

    def _profile_results() -> tuple[list[MatchResult], list[Opportunity]]:
        r = repo()
        try:
            cv = r.latest_cv()
            everything = r.list_opportunities()
            tracked = r.applications()
        finally:
            r.close()
        opps = [o for o in everything if keep(o.source_id, show_demo)]
        if not cv or not cv.get("confirmed_profile_json"):
            return [], opps
        profile = CandidateProfile.model_validate_json(str(cv["confirmed_profile_json"]))
        lessons = learn(tracked, {o.id: o for o in everything})
        return match_all(opps, profile, as_of(opps), lessons), opps

    def _draft_context(opportunity_id: str) -> dict[str, Any]:
        r = repo()
        try:
            o = r.get(opportunity_id)
            cv = r.latest_cv()
            saved = r.get_draft(opportunity_id)
            name = r.get_state("applicant_name") or ""
            ready = r.pack().get(opportunity_id, set())
        finally:
            r.close()
        if o is None or not keep(o.source_id, show_demo):
            raise HTTPException(status_code=404, detail="unknown listing")
        pack = pack_for(o, ready)
        if not cv or not cv.get("confirmed_profile_json"):
            return {"o": o, "no_profile": True, "pack": pack}
        profile = CandidateProfile.model_validate_json(str(cv["confirmed_profile_json"]))
        src = _registry().get(o.source_id)
        fresh = build_draft(o, profile, src.official_domains if src else (), name)
        to = (
            saved["to_addr"]
            if saved
            else (fresh.route.to or "" if fresh.route.how == "email" else "")
        )
        subject = saved["subject"] if saved else fresh.subject
        body = saved["body"] if saved else fresh.body
        gaps = GAP.findall(f"{subject}\n{body}")
        can_send = not gaps and bool(to) and bool(EMAIL_ONLY.fullmatch(to))
        return {
            "o": o,
            "no_profile": False,
            "draft": fresh,
            "to": to,
            "subject": subject,
            "body": body,
            "name": name,
            "gaps": gaps,
            "saved": saved,
            "gmail": gmail_compose_url(to, subject, body) if can_send else None,
            "mailto": mailto_url(to, subject, body) if can_send else None,
            "official": _safe_link(o.candidate.apply_url.value) or _safe_link(o.canonical_url),
            "pack": pack,
        }

    @app.get("/drafts/{opportunity_id:path}", response_class=HTMLResponse)
    def draft_page(opportunity_id: str) -> HTMLResponse:
        ctx = _draft_context(opportunity_id)
        html = env.get_template("draft.html").render(nav="applications", csrf=token, **ctx)
        return HTMLResponse(html)

    @app.post("/drafts/{opportunity_id:path}")
    def draft_save(
        opportunity_id: str,
        csrf: str = Form(...),
        action: str = Form("save"),
        to: str = Form(""),
        subject: str = Form(""),
        body: str = Form(""),
        name: str = Form(""),
    ) -> RedirectResponse:
        """Save your edits (or start over). Nothing is sent from here."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        to = to.strip()
        if to and not EMAIL_ONLY.fullmatch(to):
            raise HTTPException(status_code=400, detail="'To' must be one email address")
        if len(body) > 8000 or len(subject) > 300 or len(name) > 120:
            raise HTTPException(status_code=400, detail="draft too long")
        r = repo()
        try:
            o = r.get(opportunity_id)
            if o is None:
                raise HTTPException(status_code=404, detail="unknown listing")
            if action == "reset":
                r.delete_draft(opportunity_id)
            else:
                if name.strip():
                    r.set_state("applicant_name", name.strip())
                r.save_draft(opportunity_id, to, subject.strip(), body.replace("\r\n", "\n"))
        finally:
            r.close()
        return RedirectResponse(f"/drafts/{quote(opportunity_id, safe=':')}#send", status_code=303)

    @app.post("/pack/{opportunity_id:path}")
    def pack_tick(
        opportunity_id: str, csrf: str = Form(...), item: str = Form(...), ready: str = Form("1")
    ) -> RedirectResponse:
        """Tick a document as ready (or not) for one listing."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        if item not in REQUIREMENT_KEYS:
            raise HTTPException(status_code=400, detail="unknown document")
        r = repo()
        try:
            o = r.get(opportunity_id)
            if o is None or not keep(o.source_id, show_demo):
                raise HTTPException(status_code=404, detail="unknown listing")
            r.set_pack_item(opportunity_id, item, ready == "1")
        finally:
            r.close()
        return RedirectResponse(f"/drafts/{quote(opportunity_id, safe=':')}#pack", status_code=303)

    @app.post("/recommenders")
    def recommenders_edit(
        csrf: str = Form(...),
        action: str = Form("add"),
        rec_id: str = Form(""),
        name: str = Form(""),
        role: str = Form(""),
        opportunity_id: str = Form(""),
        status: str = Form("to_ask"),
    ) -> RedirectResponse:
        """Keep track of who you asked for a letter. Name and role only."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        if status not in REC_STATUSES or action not in ("add", "update", "delete"):
            raise HTTPException(status_code=400, detail="unknown status")
        r = repo()
        try:
            if action == "delete":
                r.delete_recommender(rec_id)
            elif action == "update":
                rec = next((x for x in r.recommenders() if x["id"] == rec_id), None)
                if rec is None:
                    raise HTTPException(status_code=404, detail="unknown recommender")
                r.save_recommender(
                    str(rec["name"]), str(rec["role"]), rec["opportunity_id"], status, rec_id
                )
            else:
                name = " ".join(name.split())[:80]
                if not name:
                    raise HTTPException(status_code=400, detail="name needed")
                if opportunity_id and r.get(opportunity_id) is None:
                    raise HTTPException(status_code=404, detail="unknown listing")
                r.save_recommender(
                    name, " ".join(role.split())[:80], opportunity_id or None, status
                )
        finally:
            r.close()
        return RedirectResponse("/applications#letters", status_code=303)

    @app.post("/applications/mark")
    def mark_application(
        csrf: str = Form(...),
        opportunity_id: str = Form(...),
        status: str = Form(...),
        back: str = Form("/applications"),
    ) -> RedirectResponse:
        """Record the student's own step: saved, applied, replied, ... or remove it."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        if status != "remove" and status not in STATUSES:
            raise HTTPException(status_code=400, detail="unknown status")
        r = repo()
        try:
            if r.get(opportunity_id) is None:
                raise HTTPException(status_code=404, detail="unknown listing")
            r.set_application(opportunity_id, None if status == "remove" else status)
        finally:
            r.close()
        target = back if back in ("/applications", "/matches", "/dashboard") else "/applications"
        anchor = "#r-" + opportunity_id.replace(":", "-") if target != "/applications" else ""
        return RedirectResponse(f"{target}{anchor}", status_code=303)

    @app.post("/applications/inbox")
    def resolve_inbox(
        csrf: str = Form(...), finding_id: str = Form(...), action: str = Form(...)
    ) -> RedirectResponse:
        """You decide on a reply the reader was unsure about: apply its step, or not."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        if action not in ("apply", "dismiss"):
            raise HTTPException(status_code=400, detail="unknown action")
        r = repo()
        try:
            f = next((x for x in r.mail_findings() if x.id == finding_id), None)
            if f is None or f.decision != "review":
                raise HTTPException(status_code=404, detail="nothing to decide")
            if action == "apply" and f.opportunity_id and f.new_status in STATUSES:
                r.set_application(f.opportunity_id, f.new_status)
            r.resolve_mail(finding_id)
        finally:
            r.close()
        return RedirectResponse("/applications#inbox", status_code=303)

    @app.get("/applications", response_class=HTMLResponse)
    def applications_screen() -> HTMLResponse:
        today = datetime.now(UTC).date()
        r = repo()
        try:
            tracked = r.applications()
            by_id = {o.id: o for o in r.list_opportunities()}
            mail = r.mail_findings()
            last_check = r.last_mail_check()
            ready_by = r.pack()
            recs = r.recommenders()
        finally:
            r.close()
        latest: dict[str, Any] = {}
        for f in mail:  # newest first
            if f.opportunity_id and f.decision != "suspicious":
                latest.setdefault(f.opportunity_id, f)

        def _title(oid: str | None) -> str:
            o = by_id.get(oid or "")
            return str(o.candidate.title.value or o.title) if o else "a listing"

        review = [
            {"f": f, "title": _title(f.opportunity_id), "also": [_title(x) for x in f.also]}
            for f in mail
            if f.decision == "review"
        ]
        fake = [
            {"f": f, "title": _title(f.opportunity_id)} for f in mail if f.decision == "suspicious"
        ]
        rows: list[dict[str, Any]] = []
        for app_row in tracked.values():
            o = by_id.get(app_row.opportunity_id)
            if o is None:
                continue
            c = o.candidate
            rows.append(
                {
                    "a": app_row,
                    "id": o.id,
                    "title": c.title.value or "untitled listing",
                    "org": c.organization.value,
                    "deadline": o.deadline,
                    "link": apply_target(c)[0],
                    "direct": apply_target(c)[1],
                    "waiting": app_row.days_waiting(today),
                    "mail": latest.get(o.id),
                    "pack": pack_for(o, ready_by.get(o.id, set())),
                    "follow_up": app_row.needs_follow_up(today),
                }
            )
        groups = [
            (
                key,
                title,
                sorted(
                    (x for x in rows if x["a"].status in statuses),
                    key=lambda x: (-(x["waiting"] or 0), str(x["title"])),
                ),
            )
            for key, title, statuses in APP_GROUPS
        ]
        html = env.get_template("applications.html").render(
            nav="applications",
            groups=groups,
            total=len(rows),
            pending=sum(1 for x in rows if x["a"].status == "applied"),
            heard=sum(1 for x in rows if x["a"].status in ("replied", "interview", "offer")),
            statuses=STATUSES,
            labels=STATUS_LABELS,
            follow_up_days=FOLLOW_UP_AFTER_DAYS,
            csrf=token,
            review=review,
            fake=fake,
            last_check=last_check,
            kind_labels={k.value: v for k, v in KIND_LABELS.items()},
            recs=recs,
            rec_labels=REC_STATUSES,
            lessons=learn(tracked, by_id, today),
            dims=DIMENSIONS,
            min_total=MIN_SENT_TOTAL,
            min_group=MIN_SENT_GROUP,
            nudges=letter_nudges(
                [by_id[x] for x in tracked if x in by_id],
                {k for k, v in tracked.items() if v.status in ("saved", "applied")},
                recs,
                today,
            ),
            titles={
                k: str(by_id[k].candidate.title.value or by_id[k].title)
                for k in tracked
                if k in by_id
            },
        )
        return HTMLResponse(html)

    @app.post("/dashboard/alerts/seen")
    def alerts_seen(
        csrf: str = Form(...), opportunity_id: str = Form(""), kind: str = Form("")
    ) -> RedirectResponse:
        """Mark one alert as dealt with, or every alert shown when no id is given."""
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        results, _ = _profile_results()
        r = repo()
        try:
            current = compute_alerts(results, r.alert_marks())
            wanted = [
                a.mark
                for a in current
                if not opportunity_id
                or (a.opportunity_id == opportunity_id and a.kind.value == kind)
            ]
            r.mark_alerts(wanted)
        finally:
            r.close()
        return RedirectResponse("/alerts", status_code=303)

    @app.get("/dashboard/deadlines.ics")
    def deadlines_ics() -> Response:
        """Calendar file with every tracked deadline and reminders 7 and 2 days before."""
        results, opps = _profile_results()
        links: dict[str, str] = {}
        for o in opps:
            link = _safe_link(o.candidate.apply_url.value)
            if link:
                links[o.id] = link
        return Response(
            calendar(results, links),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="backtoit-deadlines.ics"'},
        )

    def _push_pending() -> int:
        """Send alerts not yet on the phone. Returns how many; 0 when phone alerts are off."""
        r = repo()
        try:
            settings = r.phone_settings()
            cv = r.latest_cv()
            # Fictional demo listings never go to a phone, whatever the page shows.
            opps = [o for o in r.list_opportunities() if not is_demo(o.source_id)]
            marks = r.alert_marks()
            pushed = r.alert_pushes()
        finally:
            r.close()
        if not settings or not settings[2] or not cv or not cv.get("confirmed_profile_json"):
            return 0
        profile = CandidateProfile.model_validate_json(str(cv["confirmed_profile_json"]))
        # Deadlines count down in real time, even if the sources were last read days ago.
        today = max(as_of(opps), datetime.now(UTC).date())
        alerts = compute_alerts(match_all(opps, profile, today), marks)
        links = {o.id: _safe_link(o.candidate.apply_url.value) for o in opps}
        sent = push_alerts(alerts, pushed, links, settings[0], settings[1], post)
        if sent:
            r = repo()
            try:
                r.record_pushes(sent)
            finally:
                r.close()
        return len(sent)

    def _check(csrf: str) -> None:
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")

    @app.post("/dashboard/phone/on")
    def phone_on(csrf: str = Form(...)) -> RedirectResponse:
        _check(csrf)
        r = repo()
        try:
            current = r.phone_settings()
            server, topic = (current[0], current[1]) if current else (DEFAULT_SERVER, new_topic())
            r.save_phone_settings(server, topic, True)
        finally:
            r.close()
        return RedirectResponse("/alerts?msg=phone_on#phone", status_code=303)

    @app.post("/dashboard/phone/off")
    def phone_off(csrf: str = Form(...)) -> RedirectResponse:
        _check(csrf)
        r = repo()
        try:
            current = r.phone_settings()
            if current:
                r.save_phone_settings(current[0], current[1], False)
        finally:
            r.close()
        return RedirectResponse("/alerts?msg=phone_off#phone", status_code=303)

    @app.post("/dashboard/phone/test")
    def phone_test(csrf: str = Form(...)) -> RedirectResponse:
        _check(csrf)
        r = repo()
        try:
            current = r.phone_settings()
        finally:
            r.close()
        if not current or not current[2]:
            return RedirectResponse("/alerts?msg=phone_off#phone", status_code=303)
        try:
            send(current[0], current[1], welcome_message(), post)
        except PhoneAlertError:
            return RedirectResponse("/alerts?msg=phone_failed#phone", status_code=303)
        return RedirectResponse("/alerts?msg=phone_tested#phone", status_code=303)

    @app.post("/dashboard/phone/send")
    def phone_send(csrf: str = Form(...)) -> RedirectResponse:
        _check(csrf)
        try:
            n = _push_pending()
        except PhoneAlertError:
            return RedirectResponse("/alerts?msg=phone_failed#phone", status_code=303)
        return RedirectResponse(
            f"/alerts?msg={'phone_sent' if n else 'phone_nothing'}#phone", status_code=303
        )

    if push_every_seconds:
        interval = max(60.0, push_every_seconds)

        async def push_loop() -> None:
            log = get_logger(component="phone")
            while True:
                await asyncio.sleep(interval)
                try:
                    n = await asyncio.to_thread(_push_pending)
                    if n:
                        log.info("phone_alerts_sent", count=n)
                except PhoneAlertError as e:
                    log.warning("phone_alerts_failed", error=str(e))
                except Exception as e:  # keep the loop alive; the next hour retries
                    log.warning("phone_alerts_error", error=type(e).__name__)

        async def start_push_loop() -> None:
            app.state.push_task = asyncio.create_task(push_loop())

        app.router.on_startup.append(start_push_loop)

    @app.post("/dashboard/forget")
    def forget_cv(csrf: str = Form(...)) -> RedirectResponse:
        if not hmac.compare_digest(csrf, token):
            raise HTTPException(status_code=403, detail="invalid form token")
        r = repo()
        try:
            r.forget_cv()
        finally:
            r.close()
        return RedirectResponse("/cv?msg=forgotten", status_code=303)

    return app


_DASH_MESSAGES = dict(
    uploaded="CV read. Check what BackToIt found below, correct anything wrong, then confirm.",
    upload_failed="The CV was not read:",
    profile_invalid="Not saved:",
    confirmed="Profile confirmed. Results below are matched against it.",
    forgotten="Your CV and confirmed profile were deleted from this computer.",
    no_cv="Upload a CV first.",
    phone_on="Phone alerts are on. Follow the three steps below, then send a test.",
    phone_off="Phone alerts are off. Nothing is sent to your phone.",
    phone_tested="Test sent. It should appear on your phone within a few seconds.",
    phone_sent="Alerts sent to your phone.",
    phone_nothing="Nothing new to send: every current alert is already on your phone.",
    phone_failed="Could not reach the push service. Check the internet connection and try again.",
)


_ERRORS = {
    "ack": "This listing is uncertain or its official sources disagree. Tick the box to "
    "confirm you have checked the official page yourself before marking it ready.",
    "refused": "That decision was refused: rejected, expired and closed listings cannot "
    "be marked ready.",
}
