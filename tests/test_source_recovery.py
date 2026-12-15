from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from ai_daily.config import load_config
from ai_daily.item_store import ItemStore
from ai_daily.models import SourceConfig, SourceHealth, SourceTier
from ai_daily.sources import Collector

NOW = datetime(2026, 12, 15, 4, tzinfo=UTC)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def allow(_url: str) -> None:
        pass

    monkeypatch.setattr("ai_daily.sources._validate_public_dns", allow)


@pytest.mark.parametrize(
    ("name", "path", "title"),
    [
        ("claude-blog", "/resources/articles/router", "Dec 10, 2026"),
        ("anthropic-engineering", "/research/new-api", "Dec 10, 2026"),
        ("github-ai-blog", "/ai-and-ml/github-copilot/new-release/", "Dec 10, 2026"),
        ("aisi-blog", "/blog/evaluation", "Read the report"),
    ],
)
async def test_relocated_article_and_verified_date(name: str, path: str, title: str) -> None:
    source = next(s for s in load_config().sources if s.name == name)
    index = f'<a href="/ai-and-ml/github-copilot/">Category</a><a href="{path}">{title}</a>'
    index += '<a href="/ai-and-ml/page/2/">Page 2</a>'
    article = """<head><title>Evaluation</title></head>
    <section class="interior-hero"><div class="breadcrumb">
    <span>Blog</span><span>Dec 10, 2026</span></div></section>
    <main><h1>Evaluation</h1><p>Content</p></main>"""

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=article if request.url.path == path else index)

    async with Collector(httpx.MockTransport(respond)) as collector:
        items, health = await collector.collect([source])
    assert health[0].status == "ok"
    assert [item.url.path for item in items] == [path]
    assert items[0].published_at == datetime(2026, 12, 10, tzinfo=UTC)


@pytest.mark.parametrize(
    ("code", "body", "reason"),
    [
        (403, "private", "HTTP 403"),
        (200, "<html>private</html>", "HTML instead of a feed"),
        (200, "<rss><channel /></rss>", "feed has no entries"),
        (302, "", "source redirect left its configured HTTPS origin"),
    ],
)
async def test_public_failure_details_exclude_untrusted_values(
    code: int, body: str, reason: str
) -> None:
    source = SourceConfig(name="feed", kind="rss", url="https://site.example/?private", tier="A")

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            code, text=body, headers={"Location": "https://other.example/private"}
        )

    async with Collector(httpx.MockTransport(respond)) as collector:
        _, health = await collector.collect([source])
    assert health[0].error_detail == reason
    assert "private" not in health[0].model_dump_json()


def test_history_includes_both_round_types_and_ignores_absent_sources(tmp_path: Path) -> None:
    good = SourceHealth(source="lab", tier=SourceTier.A, status="ok", item_count=1, latency_ms=1)
    bad = good.model_copy(update={"status": "failed", "item_count": 0, "error": "TimeoutError"})
    other = bad.model_copy(update={"source": "other"})
    with ItemStore(tmp_path / "db") as store:
        for days, row in [(9, good), (7, good), (6, bad), (4, other), (1, bad)]:
            stamp = NOW - timedelta(days=days)
            store.record_round("collect", stamp, stamp, [row])
        store.record_round("publish", NOW, NOW, [bad, other])
        report = store.with_history([bad, other], NOW)
        assert report[0].history.consecutive_failures == 3
        assert report[0].history.last_success_at == NOW - timedelta(days=7)
        assert report[0].history.attempts_7d == 4
        assert report[0].history.success_rate_7d == 0.25
        assert report[1].history.last_success_at is None
        assert report[1].history.consecutive_failures == 2
        assert report[1].history.success_rate_7d == 0
        recovered = good.model_copy(update={"status": "partial"})
        later = NOW + timedelta(hours=1)
        store.record_round("collect", later, later, [recovered])
        result = store.with_history([recovered], later)[0].history
        assert result.consecutive_failures == 0
        assert result.last_success_at == later
        assert result.success_rate_7d == 0.25


async def test_timeout_detail_uses_only_the_configured_limit() -> None:
    source = next(s for s in load_config().sources if s.name == "cls-depth")

    def timeout(request: httpx.Request) -> httpx.Response:
        assert request.extensions["timeout"]["read"] == 60
        raise TimeoutError("private")

    async with Collector(httpx.MockTransport(timeout)) as collector:
        _, health = await collector.collect([source])
    assert health[0].error_detail == "request timed out after 60s"


async def test_aisi_does_not_use_a_date_from_unrelated_navigation() -> None:
    source = next(s for s in load_config().sources if s.name == "aisi-blog")
    index = '<a href="/blog/report">Report</a>'
    article = """<head><title>Report</title></head><body>
      <nav><div class="breadcrumb">Dec 10, 2026</div></nav><main>Report</main></body>"""

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=index if request.url.path == "/blog" else article)

    async with Collector(httpx.MockTransport(respond)) as collector:
        items, health = await collector.collect([source])
    assert not items
    assert health[0].error_detail == "source returned no verified publication dates"


async def test_leiphone_fetches_article_once_and_keeps_time_and_body() -> None:
    source = next(s for s in load_config().sources if s.name == "leiphone")
    path = "/category/industrynews/AbCd1234.html"
    index = f"""
    <a href="https://other.example{path}">External</a><a href="/category/ai/">Index</a>
    <a href="https://www.leiphone.com{path}"><img></a><a href="{path}">AI news</a>"""
    article = """<head><title>AI news</title></head><body>
    <table><tr><td class="time">2026-12-15 14:07</td></tr></table>
    <div class="lph-article-comView"><p>First paragraph.</p><p>Second paragraph.</p></div>
    <div class="realted-article">Unrelated</div></body>"""
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=index if request.url.path == "/" else article)

    async with Collector(httpx.MockTransport(respond)) as collector:
        items, health = await collector.collect([source])
    assert health[0].status == "ok"
    assert calls == ["https://www.leiphone.com/", f"https://www.leiphone.com{path}"]
    assert items[0].published_at == datetime(2026, 12, 15, 6, 7, tzinfo=UTC)
    assert items[0].summary == "First paragraph. Second paragraph."


@pytest.mark.parametrize("timeout_type", [TimeoutError, httpx.ReadTimeout])
async def test_cls_recovers_from_one_timeout_in_one_round(timeout_type, caplog) -> None:
    source = next(s for s in load_config().sources if s.name == "cls-depth")
    feed = """<rss version="2.0"><channel><item><title>AI</title>
    <link>https://www.cls.cn/detail/12345</link>
    <pubDate>Tue, 15 Dec 2026 04:16:53 GMT</pubDate></item></channel></rss>"""
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.extensions["timeout"]["read"]))
        if len(calls) == 1:
            raise timeout_type("private")
        return httpx.Response(200, text=feed)

    async with Collector(httpx.MockTransport(respond)) as collector:
        items, health = await collector.collect([source])
    assert calls == [(str(source.url), 60)] * 2
    assert len(items) == len(health) == 1
    assert health[0].status == "ok" and health[0].error is None
    assert "cls-depth" in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize(("name", "expected"), [("cls-depth", 2), ("x-kimi", 1)])
async def test_timeout_retries_are_bounded_and_opt_in(name: str, expected: int) -> None:
    source = next(s for s in load_config().sources if s.name == name)
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise TimeoutError("private")

    async with Collector(httpx.MockTransport(respond)) as collector:
        items, health = await collector.collect([source])
    assert calls == expected
    assert not items and len(health) == 1
    assert health[0].status == "failed"
    assert health[0].error_detail == f"request timed out after {source.timeout_seconds:g}s"


async def test_cls_does_not_retry_permanent_errors() -> None:
    source = next(s for s in load_config().sources if s.name == "cls-depth")
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403)

    async with Collector(httpx.MockTransport(respond)) as collector:
        _, health = await collector.collect([source])
    assert calls == 1
    assert health[0].error_detail == "HTTP 403"


async def test_cls_timeout_and_server_errors_share_attempt_limit() -> None:
    source = next(s for s in load_config().sources if s.name == "cls-depth")
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise httpx.ReadTimeout("private")
        return httpx.Response(503, headers={"Retry-After": "0"})

    async with Collector(httpx.MockTransport(respond)) as collector:
        _, health = await collector.collect([source])
    assert calls == 3
    assert health[0].error == "ReadTimeout"
