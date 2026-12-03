from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import httpx
import pytest
import respx

from price_monitor.config import Settings
from price_monitor.scrapers import BooksScraper, build_scrapers
from price_monitor.scrapers.books import parse_listing

PAGE1 = "https://books.toscrape.com/catalogue/page-1.html"


def test_parse_listing_extracts_all_fields(fixture_html: Callable[[str], str]) -> None:
    records = parse_listing(fixture_html("books_page1.html"), PAGE1)
    assert len(records) == 20
    first = records[0]
    assert first["external_id"] == "a-light-in-the-attic_1000"
    assert first["title"] == "A Light in the Attic"  # full title from the title attribute
    assert (
        first["url"] == "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
    )
    assert first["price"] == "£51.77"
    assert first["currency"] == "GBP"
    assert first["in_stock"] is True
    assert first["rating"] == 3
    assert first["image_url"].startswith("https://books.toscrape.com/media/cache/")


def test_parse_listing_is_valid_against_snapshot_model(
    settings: Settings, fixture_html: Callable[[str], str]
) -> None:
    scraper = BooksScraper(settings)
    result = scraper.validate(parse_listing(fixture_html("books_page50.html"), PAGE1))
    assert result.invalid == 0
    assert len(result.snapshots) == 20
    assert all(s.source == "books" and s.price > 0 for s in result.snapshots)
    assert len({s.external_id for s in result.snapshots}) == 20


def test_malformed_records_are_skipped_not_fatal(
    settings: Settings, fixture_html: Callable[[str], str], caplog: pytest.LogCaptureFixture
) -> None:
    records = parse_listing(fixture_html("books_malformed.html"), PAGE1)
    assert len(records) == 5
    result = BooksScraper(settings).validate(records)
    assert [s.external_id for s in result.snapshots] == ["good-book_1"]
    assert result.snapshots[0].price == Decimal("10.50")
    assert result.snapshots[0].rating == 4
    assert result.invalid == 4
    assert "skipping invalid record" in caplog.text


@respx.mock
async def test_books_scraper_fetches_configured_pages(
    settings: Settings, fixture_html: Callable[[str], str]
) -> None:
    settings = settings.model_copy(update={"books_pages": 2})
    respx.get("https://books.toscrape.com/robots.txt").mock(return_value=httpx.Response(404))
    p1 = respx.get(PAGE1).mock(
        return_value=httpx.Response(200, text=fixture_html("books_page1.html"))
    )
    p2 = respx.get("https://books.toscrape.com/catalogue/page-2.html").mock(
        return_value=httpx.Response(200, text=fixture_html("books_page50.html"))
    )
    result = await BooksScraper(settings).scrape()
    assert p1.called
    assert p2.called
    assert len(result.snapshots) == 40
    assert p1.calls[0].request.headers["user-agent"] == settings.user_agent


@respx.mock
async def test_books_scraper_honours_robots_txt(settings: Settings) -> None:
    settings = settings.model_copy(update={"books_pages": 1})
    respx.get("https://books.toscrape.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /catalogue/\n")
    )
    page = respx.get(PAGE1).mock(return_value=httpx.Response(200, text=""))
    result = await BooksScraper(settings).scrape()
    assert not page.called
    assert result.snapshots == []


@respx.mock
async def test_books_scraper_raises_when_every_page_fails(settings: Settings) -> None:
    settings = settings.model_copy(update={"books_pages": 1, "http_max_retries": 2})
    respx.get("https://books.toscrape.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get(PAGE1).mock(return_value=httpx.Response(503))
    with pytest.raises(Exception, match="503"):
        await BooksScraper(settings).scrape()


def test_build_scrapers_selects_sources(settings: Settings) -> None:
    assert [s.source for s in build_scrapers(settings, "all")] == ["books", "demo"]
    assert [s.source for s in build_scrapers(settings, "books")] == ["books"]
    with pytest.raises(ValueError, match="unknown source"):
        build_scrapers(settings, "amazon")


@pytest.mark.parametrize(
    ("href", "image", "price"),
    [
        ("bad/index.html", "good.jpg", "£1,99"),
        ("bad/index.html", "good.jpg", "£" + "9" * 40),
        ("https://[invalid/index.html", "good.jpg", "£10.00"),
        ("https://host:bad/index.html", "good.jpg", "£10.00"),
        ("https://?bad", "good.jpg", "£10.00"),
        ("bad/\x7f/index.html", "good.jpg", "£10.00"),
    ],
)
@respx.mock
async def test_malformed_listing_is_counted_without_losing_page(
    settings: Settings, href: str, image: str, price: str
) -> None:
    settings = settings.model_copy(update={"books_pages": 1, "respect_robots_txt": False})
    html = f"""
        <article class="product_pod">
          <h3><a href="{href}">Bad Book</a></h3>
          <img src="{image}"><p class="price_color">{price}</p>
        </article>
        <article class="product_pod">
          <h3><a href="good/index.html">Good Book</a></h3>
          <p class="price_color">£12.34</p>
        </article>
    """
    respx.get(PAGE1).mock(return_value=httpx.Response(200, text=html))

    result = await BooksScraper(settings).scrape()

    assert result.invalid == 1
    assert [snapshot.external_id for snapshot in result.snapshots] == ["good"]


@pytest.mark.parametrize("image", ["https://[invalid/image.jpg", "//", "image\x7f.jpg"])
def test_invalid_image_is_logged_without_discarding_listing(
    settings: Settings, image: str, caplog: pytest.LogCaptureFixture
) -> None:
    html = f"""
        <article class="product_pod">
          <h3><a href="good/index.html">Good Book</a></h3>
          <img src="{image}"><p class="price_color">£12.34</p>
        </article>
    """
    result = BooksScraper(settings).validate(parse_listing(html, PAGE1))

    assert result.invalid == 0
    (snapshot,) = result.snapshots
    assert snapshot.image_url is None
    assert snapshot.url.endswith("/good/index.html")
    assert "invalid image_url" in caplog.text
