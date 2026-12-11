"""HTML career-page adapter. Static HTML only; Playwright is a later, opt-in fallback."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from opportunity_atlas.adapters.common import claim, clean_text, find_labeled, guess_kind
from opportunity_atlas.domain.models import ListingCandidate, Source


def _first(el: Tag, *selectors: str) -> tuple[Tag, str] | None:
    for s in selectors:
        found = el.select_one(s)
        if isinstance(found, Tag):
            return found, s
    return None


_BADGES = ".pill, .badge, .label, .tag, .sr-only, .visually-hidden"
_COPYRIGHT = re.compile(r"(?i)^\s*(?:copyright\s*)?(?:\u00a9|\(c\))?\s*(?:\d{4}\s*)?")
_RIGHTS = re.compile(r"(?i)[.\s\u2014-]*all rights reserved.*$")


def _title_text(el: Tag) -> str:
    """Heading text without status pills ("Closed", "New") styled inside it."""
    copy = BeautifulSoup(str(el), "html.parser")
    for badge in copy.select(_BADGES):
        badge.decompose()
    return clean_text(copy.get_text(" "))


def _organization_from(text: str | None) -> str | None:
    """Organization name from a copyright line.

    '\u00a9 2026 Higher Education Council. All rights reserved.' -> 'Higher Education Council'
    """
    if not text:
        return None
    name = _RIGHTS.sub("", _COPYRIGHT.sub("", text)).strip(" .,-\u2014")
    return name or None


def parse_career_page(source: Source, html: str, page_url: str) -> list[ListingCandidate]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    selector = source.list_selector or "article"
    org_el = soup.select_one("meta[property='og:site_name']")
    org = clean_text(str(org_el.get("content", ""))) if isinstance(org_el, Tag) else None
    org_quote, org_sel = org, "meta[property='og:site_name']"
    if not org and source.organization_selector:
        found = soup.select_one(source.organization_selector)
        if isinstance(found, Tag):
            org_quote = clean_text(found.get_text(" "))
            org = _organization_from(org_quote)
            org_sel = source.organization_selector

    out: list[ListingCandidate] = []
    for i, el in enumerate(soup.select(selector), start=1):
        base = f"{selector}:nth-of-type({i})"
        # Cards on job boards often carry the title only as the link text.
        title_hit = _first(el, "[data-field=title]", "h1", "h2", "h3", "h4") or (
            (el, "") if el.name == "a" and el.get("href") else _first(el, "a[href]")
        )
        link_hit = _first(el, "a[data-field=apply]", "a[href]") or (
            (el, "") if el.name == "a" and el.get("href") else None
        )
        text = clean_text(el.get_text("\n"), keep_lines=True)
        title = _title_text(title_hit[0]) if title_hit else None
        href = link_hit[0].get("href") if link_hit else None
        apply_url = urljoin(page_url, str(href)) if href else None

        dl_hit = _first(el, "[data-field=deadline]", ".deadline")
        dl_val: str | None
        dl_quote: str | None
        dl_sel: str | None
        if dl_hit:
            dl_val = clean_text(dl_hit[0].get_text(" "))
            dl_quote, dl_sel = dl_val, f"{base} {dl_hit[1]}"
            labeled = find_labeled(dl_val or "", "deadline")
            if labeled:
                dl_val = labeled[0]
        else:
            labeled = find_labeled(text, "deadline")
            dl_val, dl_quote, dl_sel = (
                (labeled[0], labeled[1], None) if labeled else (None, None, None)
            )

        loc_hit = _first(el, "[data-field=location]", ".location")
        loc_val = clean_text(loc_hit[0].get_text(" ")) if loc_hit else None
        if loc_val:
            labeled_loc = find_labeled(loc_val, "location")
            if labeled_loc:
                loc_val = labeled_loc[0]

        out.append(
            ListingCandidate(
                source_id=source.id,
                source_url=source.url,
                title=claim(
                    page_url,
                    title,
                    quote=title,
                    selector=f"{base} {title_hit[1]}".strip() if title_hit else None,
                ),
                organization=claim(page_url, org, quote=org_quote, selector=org_sel),
                apply_url=claim(
                    page_url,
                    apply_url,
                    selector=f"{base} {link_hit[1]}".strip() if link_hit else None,
                ),
                deadline_text=claim(page_url, dl_val, quote=dl_quote, selector=dl_sel),
                location=claim(
                    page_url,
                    loc_val,
                    quote=loc_val,
                    selector=f"{base} {loc_hit[1]}" if loc_hit else None,
                ),
                description=claim(page_url, text, selector=base),
                kind=guess_kind(title or "", text),
            )
        )
    return out
