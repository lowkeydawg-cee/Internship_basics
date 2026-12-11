"""RSS 2.0 / Atom adapter. Uses defusedxml so hostile feeds cannot trigger XXE or bombs."""

from __future__ import annotations

# Type import only; all parsing goes through defusedxml.
from xml.etree.ElementTree import Element  # nosec B405

from defusedxml import ElementTree as SafeET

from opportunity_atlas.adapters.common import (
    claim,
    clean_text,
    find_labeled,
    guess_kind,
    html_to_text,
)
from opportunity_atlas.domain.models import ListingCandidate, Source

ATOM = "{http://www.w3.org/2005/Atom}"


class FeedParseError(ValueError):
    pass


def _text(el: Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    return el.text


def parse_feed(source: Source, xml_text: str, feed_url: str) -> list[ListingCandidate]:
    try:
        root = SafeET.fromstring(xml_text)
    except Exception as exc:
        raise FeedParseError(f"could not parse feed: {exc}") from exc

    if root.tag == f"{ATOM}feed":
        channel_title = _text(root.find(f"{ATOM}title"))
        items = root.findall(f"{ATOM}entry")
        atom = True
    else:
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("no <channel> in RSS feed")
        channel_title = _text(channel.find("title"))
        items = channel.findall("item")
        atom = False

    out: list[ListingCandidate] = []
    for i, item in enumerate(items, start=1):
        sel = f"{'entry' if atom else 'item'}[{i}]"
        if atom:
            title = _text(item.find(f"{ATOM}title"))
            link_el = item.find(f"{ATOM}link")
            link = link_el.get("href") if link_el is not None else None
            body = _text(item.find(f"{ATOM}content")) or _text(item.find(f"{ATOM}summary"))
        else:
            title = _text(item.find("title"))
            link = _text(item.find("link"))
            body = _text(item.find("description"))
        title_c = clean_text(title) if title else None
        desc = html_to_text(body) if body else None
        # Some publishers state the deadline only in the title ("... - Deadline: 11 December").
        deadline = find_labeled(desc or "", "deadline") or find_labeled(title_c or "", "deadline")
        location = find_labeled(desc or "", "location")
        org = clean_text(channel_title) if channel_title else None
        out.append(
            ListingCandidate(
                source_id=source.id,
                source_url=source.url,
                title=claim(feed_url, title_c, selector=f"{sel}/title", quote=title_c),
                organization=claim(feed_url, org, selector="channel/title", quote=org),
                apply_url=claim(feed_url, link.strip() if link else None, selector=f"{sel}/link"),
                deadline_text=claim(
                    feed_url,
                    deadline[0] if deadline else None,
                    quote=deadline[1] if deadline else None,
                ),
                location=claim(
                    feed_url,
                    location[0] if location else None,
                    quote=location[1] if location else None,
                ),
                description=claim(feed_url, desc, selector=f"{sel}/description"),
                kind=guess_kind(title_c or "", desc or ""),
            )
        )
    return out
