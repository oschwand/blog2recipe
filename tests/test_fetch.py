from collections.abc import Iterator

import pytest
from lightpanda import Browser

from blog2recipe.errors import FetchError
from blog2recipe.fetch import STRIP_LEVEL_NAMES, fetch_page


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with Browser() as instance:
        yield instance


def test_fetch_reads_recipe_and_comments(http_server: str, browser: Browser):
    document = fetch_page(f"{http_server}/recipe_blog.html", browser=browser)

    assert document.http_status == 200
    assert document.final_url.endswith("/recipe_blog.html")
    assert document.title is not None
    assert document.title.startswith("Grandma's chocolate cake")
    assert "dark chocolate" in document.markdown
    assert "Preheat your oven" in document.markdown
    assert document.strip_level in STRIP_LEVEL_NAMES
    assert document.warnings == []


def test_reader_mode_drops_the_comments_unless_it_finds_too_little(http_server: str, browser: Browser):
    page = browser.new_session()
    try:
        page.goto(url=f"{http_server}/recipe_blog.html", wait_until="domcontentloaded")
        full = page.markdown()
        article = page.markdown(strip={"clutter": True})
    finally:
        page.close()

    assert "coconut oil" in full
    assert "coconut oil" not in article
    assert "dark chocolate" in article


def test_fetch_reports_http_errors(http_server: str, browser: Browser):
    with pytest.raises(FetchError) as error:
        fetch_page(f"{http_server}/missing.html", browser=browser)

    assert error.value.http_status == 404
    assert "404" in str(error.value)


def test_fetch_falls_back_to_the_full_page_for_short_pages(http_server: str, browser: Browser):
    document = fetch_page(f"{http_server}/short.html", browser=browser)

    assert document.strip_level == "none"
    assert "tea" in document.markdown


def test_fetch_reports_stages(http_server: str, browser: Browser):
    stages: list[str] = []

    fetch_page(f"{http_server}/short.html", browser=browser, on_stage=stages.append)

    assert stages == ["Fetching page"]


def test_fetch_page_starts_and_stops_its_own_browser(http_server: str):
    document = fetch_page(f"{http_server}/short.html")

    assert document.http_status == 200
