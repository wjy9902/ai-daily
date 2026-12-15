"""Parse source metadata and text without performing requests."""

from __future__ import annotations

import calendar
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any, TypedDict
from urllib.parse import urlsplit

from lxml import etree, html  # type: ignore[import-untyped]

from ai_daily.models import SourceChannel, SourceConfig, SourceRegion, SourceTier

ARTICLE_TEXT_LIMIT = 10_000


class SourceFields(TypedDict):
    source: str
    source_tier: SourceTier
    source_label: str
    source_channel: SourceChannel
    source_region: SourceRegion
    source_ai_focused: bool


def _source_fields(source: SourceConfig) -> SourceFields:
    return {
        "source": source.name,
        "source_tier": source.tier,
        "source_label": source.display_name or source.name,
        "source_channel": source.channel,
        "source_region": source.region,
        "source_ai_focused": source.ai_focused,
    }


def _published(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except (TypeError, ValueError):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                return parsed.astimezone(UTC)
            except ValueError:
                return None
    if hasattr(value, "tm_year"):
        return datetime.fromtimestamp(calendar.timegm(value), tz=UTC)
    return None


# Listing text comes from text_content(), which glues adjacent elements
# together: anthropic.com/news renders a card as "AnnouncementsSep 1, 2026Our
# most advanced…", and \b on either side of the date never matches there. The
# launch page behind it carries no date meta, so this text was its only date -
# and without one the freshness gate rejected the first-party Fable 5.1 post.
# No boundary before the month, then: "<month> <day>, <year>" is specific
# enough on its own. The year still may not run on into more digits.
DATE_RE = re.compile(
    r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\.?\s+\d{1,2},\s+\d{4})(?!\d)",
    re.IGNORECASE,
)
NUMERIC_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?\b")
PUBLISHED_META_KEYS = {
    "article:published_time",
    "citation_publication_date",
    "date",
    "datepublished",
    "dc.date",
    "dc.date.issued",
    "og:published_time",
    "parsely-pub-date",
    "pubdate",
    "publish-date",
}
ARTICLE_JSONLD_TYPES = {
    "article",
    "blogposting",
    "newsarticle",
    "report",
    "scholarlyarticle",
    "techarticle",
}
#: A date on its own, in the forms Chinese publishers actually emit.
DATE_TEXT_RE = re.compile(r"\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}")
#: A wall clock and nothing else, so a bare "13:10:50" is not read as a date.
CLOCK_TEXT_RE = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?")


def _published_from_text(value: str, default_timezone: tzinfo = UTC) -> datetime | None:
    match = DATE_RE.search(value)
    if match:
        normalized = re.sub(r"(?i)^([a-z]+)\.", r"\1", match.group(1))
        for date_format in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return (
                    datetime.strptime(normalized, date_format)
                    .replace(tzinfo=default_timezone)
                    .astimezone(UTC)
                )
            except ValueError:
                continue
    if numeric := NUMERIC_DATE_RE.search(value):
        clock = numeric.group(2) or "00:00:00"
        return (
            datetime.fromisoformat(f"{numeric.group(1)}T{clock}")
            .replace(tzinfo=default_timezone)
            .astimezone(UTC)
        )
    return None


def _title_text(value: str) -> str:
    """Collapse whitespace and resolve entities the feed escaped one time too many.

    Techmeme and TestingCatalog hand feedparser titles that still read
    "OpenAI&#x27;s Astra" and "OpenAI&#8217;s Astra" after its own unescaping
    pass. The entity reaches the page as written, and the tokenizer reads
    openaix27 and openai8217 as product names - anchors that belong to no
    product and sort ahead of the real one. The renderer escapes on output, so
    resolving here is where it belongs.
    """

    return " ".join(unescape(value).split())


def _plain_text(value: str) -> str:
    if not value:
        return ""
    try:
        text = html.fromstring(value).text_content()
    except (etree.ParserError, ValueError, TypeError):
        text = value
    return " ".join(text.split())


def _entry_body(entry: Any) -> str:
    content_values = [
        _plain_text(str(value.get("value") or ""))
        for value in entry.get("content", [])
        if isinstance(value, dict)
    ]
    content = max((value for value in content_values if value), key=len, default="")
    fallback = _plain_text(str(entry.get("summary") or entry.get("description") or ""))
    return (content or fallback)[:ARTICLE_TEXT_LIMIT]


def _meta(document: html.HtmlElement, property_name: str) -> str:
    values = document.xpath(f'//meta[@property="{property_name}"]/@content')
    return str(values[0]).strip() if values else ""


_TELEGRAM_HOSTS = {"t.me", "telegram.me", "telegram.org"}
_TELEGRAM_PAGE_SIZE = 20
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


@dataclass(frozen=True)
class TelegramPost:
    post_id: int
    url: str
    published_at: datetime | None
    lines: list[str]
    cited_source: str
    cited_url: str


def _telegram_posts(document: html.HtmlElement) -> list[TelegramPost]:
    """Read the posts a public channel's ``t.me/s/<channel>`` preview shows.

    A relay channel quotes the post it replies to inside the same bubble, and
    the quote carries the same ``tgme_widget_message_text`` class as the body.
    Only ``js-message_text`` is the body; ``js-message_reply_text`` is someone
    else's post and reading it would attribute yesterday's story to today.
    """

    posts: list[TelegramPost] = []
    for message in document.xpath('//div[contains(@class, "tgme_widget_message ") and @data-post]'):
        data_post = str(message.get("data-post"))
        channel, _, raw_id = data_post.rpartition("/")
        if not channel or not raw_id.isdigit():
            continue
        bodies = message.xpath('.//div[contains(@class, "js-message_text")]')
        if not bodies:
            continue
        body = bodies[-1]
        cited_source, cited_url = _telegram_cited_link(body)
        markup = etree.tostring(body, encoding="unicode", method="html")
        text = html.fromstring(_BR_RE.sub("\n", markup)).text_content()
        lines = [" ".join(line.split()) for line in text.split("\n")]
        lines = [line for line in lines if line]
        if lines and _is_telegram_signature(body, lines[-1]):
            lines.pop()
        if not lines:
            continue
        stamps = message.xpath('.//a[contains(@class, "tgme_widget_message_date")]/time/@datetime')
        posts.append(
            TelegramPost(
                post_id=int(raw_id),
                url=f"https://t.me/{channel}/{raw_id}",
                published_at=_published(str(stamps[0])) if stamps else None,
                lines=lines,
                cited_source=cited_source,
                cited_url=cited_url,
            )
        )
    return posts


def _telegram_cited_link(body: html.HtmlElement) -> tuple[str, str]:
    """The first link out of Telegram is the story's origin; the rest is channel plumbing."""

    for anchor in body.xpath(".//a[@href]"):
        href = str(anchor.get("href"))
        parts = urlsplit(href)
        if (
            parts.scheme == "https"
            and parts.hostname
            and parts.hostname.lower() not in _TELEGRAM_HOSTS
        ):
            return _plain_text(anchor.text_content()), href
    return "", ""


def _is_telegram_signature(body: html.HtmlElement, line: str) -> bool:
    """A closing line made only of the channel's own t.me links is a signature, not content."""

    remainder = line
    own_links = 0
    for anchor in body.xpath(".//a[@href]"):
        hostname = (urlsplit(str(anchor.get("href"))).hostname or "").lower()
        label = _plain_text(anchor.text_content())
        if hostname in _TELEGRAM_HOSTS and label and label in remainder:
            remainder = remainder.replace(label, "")
            own_links += 1
    return own_links > 0 and not re.sub(r"[\W_]+", "", remainder)


def _published_from_document(
    document: html.HtmlElement, default_timezone: tzinfo = UTC
) -> datetime | None:
    for element in document.xpath("//meta[@content]"):
        key = str(
            element.get("property") or element.get("name") or element.get("itemprop") or ""
        ).lower()
        if key in PUBLISHED_META_KEYS and (parsed := _published(element.get("content"))):
            return parsed
    for raw_value in document.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            structured = json.loads(str(raw_value))
        except (json.JSONDecodeError, TypeError):
            continue
        for value in _jsonld_published_values(structured):
            if parsed := _published(value):
                return parsed
    # AISI displays the byline in the article hero, outside <main>. Never
    # interpret a date from the site's navigation or related stories as a byline.
    if urlsplit(document.base_url or "").hostname == "www.aisi.gov.uk":
        for value in document.xpath(
            '//section[contains(@class,"interior-hero")]//*[@class="breadcrumb"]//text()'
        ):
            if DATE_RE.fullmatch(value.strip()) and (parsed := _published_from_text(value)):
                return parsed
    containers = document.xpath("(//main | //article)[1]")
    if containers:
        for value in containers[0].xpath(".//time[@datetime]/@datetime"):
            if parsed := _published(value):
                return parsed
    if parsed := _published_from_date_classes(document, default_timezone):
        return parsed
    if not containers:
        return None
    text = " ".join(" ".join(containers[0].itertext()).split())[:2000]
    return _published_from_text(text, default_timezone)


def _published_from_date_classes(
    document: html.HtmlElement, default_timezone: tzinfo
) -> datetime | None:
    """Read a byline that marks its date with a CSS class instead of markup.

    Several Chinese publishers (量子位 among them) emit no date meta tag, no
    JSON-LD and no <time> element, only `<span class="date">2026-08-13</span>`
    followed by `<span class="time">13:10:50</span>`. Without this the source
    fetches fine and then loses every item to the has-a-publication-time gate.

    Only the first date-like value is used, so a "related articles" sidebar
    further down the page cannot masquerade as the byline.
    """

    date_text: str | None = None
    clock_text: str | None = None
    for element in document.xpath(
        "//*[contains(@class, 'date') or contains(@class, 'time')"
        " or contains(@class, 'publish')][position() < 30]"
    ):
        value = " ".join(" ".join(element.itertext()).split())[:60]
        if not value:
            continue
        if date_text is None and DATE_TEXT_RE.search(value):
            date_text = value
            continue
        if clock_text is None and CLOCK_TEXT_RE.fullmatch(value):
            clock_text = value
        if date_text is not None and clock_text is not None:
            break
    if date_text is None:
        return None
    combined = f"{date_text} {clock_text}" if clock_text else date_text
    return _published_from_text(combined, default_timezone)


def _iter_jsonld_articles(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        raw_types = value.get("@type", [])
        types = raw_types if isinstance(raw_types, list) else [raw_types]
        is_article = any(str(item).lower() in ARTICLE_JSONLD_TYPES for item in types)
        if is_article:
            yield value
        for child in value.values():
            yield from _iter_jsonld_articles(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_jsonld_articles(child)


def _jsonld_published_values(value: Any) -> list[str]:
    return [
        str(article["datePublished"])
        for article in _iter_jsonld_articles(value)
        if article.get("datePublished")
    ]


def _article_text_from_document(document: html.HtmlElement) -> str:
    structured = _jsonld_article_bodies(document)
    for element in document.xpath(
        "//script | //style | //noscript | //nav | //header | //footer | //aside | //form | //svg"
    ):
        element.drop_tree()
    selectors = (
        '//*[@class="lph-article-comView"]',
        '//*[@itemprop="articleBody"]',
        "//article",
        '//*[@role="main"]',
        "//main",
        '//*[contains(concat(" ", normalize-space(@class), " "), " article-body ")]',
        '//*[contains(concat(" ", normalize-space(@class), " "), " article-content ")]',
        '//*[contains(concat(" ", normalize-space(@class), " "), " entry-content ")]',
        '//*[contains(concat(" ", normalize-space(@class), " "), " entry ")]',
        '//*[contains(concat(" ", normalize-space(@class), " "), " post-content ")]',
    )
    candidates = structured
    for selector in selectors:
        values = [
            " ".join(" ".join(element.itertext()).split()) for element in document.xpath(selector)
        ]
        values = [value for value in values if value]
        if values:
            candidates.extend(values)
            break
    if not candidates:
        return ""
    return max(candidates, key=len)[:ARTICLE_TEXT_LIMIT]


def _article_text_from_content(content: bytes, url: str) -> str:
    document = html.fromstring(content, base_url=url)
    return _article_text_from_document(document)


def _article_metadata_from_content(content: bytes, url: str) -> tuple[datetime | None, str]:
    document = html.fromstring(content, base_url=url)
    return _published_from_document(document), _article_text_from_document(document)


def _jsonld_article_bodies(document: html.HtmlElement) -> list[str]:
    found: list[str] = []
    for raw_value in document.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            structured = json.loads(str(raw_value))
        except (json.JSONDecodeError, TypeError):
            continue
        found.extend(_jsonld_body_values(structured))
    return found


def _jsonld_body_values(value: Any) -> list[str]:
    return [
        _plain_text(str(article["articleBody"]))
        for article in _iter_jsonld_articles(value)
        if article.get("articleBody")
    ]
