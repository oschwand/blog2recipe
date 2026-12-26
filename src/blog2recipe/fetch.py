"""Download a page with Lightpanda and render it as markdown.

The markdown is the reference text for everything that follows: the model only
sees blocks of it, and the quotes it returns are checked against it. Reader mode
(``clutter``) is tried first because it drops navigation and sidebars, but a
short result falls back to ``shell`` then to the full page, since a recipe does
not always live inside the article body.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from lightpanda import Browser, LightpandaError, PageResult

from .errors import FetchError
from .schema import PageDocument
from .text import MIN_CONTENT_CHARS, contains_truncation

if TYPE_CHECKING:
    from lightpanda import Session

logger = logging.getLogger(__name__)

StageCallback = Callable[[str], None]

DEFAULT_TIMEOUT_MS = 15_000
DEFAULT_MAX_BYTES = 300_000
NETWORK_IDLE_TIMEOUT_MS = 5_000

STRIP_LEVELS: tuple[tuple[str, dict[str, bool] | None], ...] = (
    ("clutter", {"clutter": True}),
    ("shell", {"shell": True}),
    ("none", None),
)
STRIP_LEVEL_NAMES = frozenset(level for level, _ in STRIP_LEVELS)


def fetch_page(
    url: str,
    *,
    browser: Browser | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    obey_robots: bool = False,
    verbose: bool = False,
    on_stage: StageCallback | None = None,
) -> PageDocument:
    """Fetch ``url`` and return its markdown; a borrowed ``browser`` stays open."""

    owns_browser = browser is None
    if owns_browser:
        browser = _start_browser(url, obey_robots=obey_robots, verbose=verbose)
    try:
        page = browser.new_session()
        try:
            return _fetch_with_page(page, url, timeout_ms=timeout_ms, max_bytes=max_bytes, on_stage=on_stage)
        finally:
            page.close()
    finally:
        if owns_browser:
            browser.close()


def _start_browser(url: str, *, obey_robots: bool, verbose: bool) -> Browser:
    try:
        return Browser(args=["--obey-robots"] if obey_robots else [], verbose=verbose)
    except LightpandaError as error:
        raise FetchError(url, f"could not start the lightpanda browser: {error}") from error


def _stage(on_stage: StageCallback | None, message: str) -> None:
    if on_stage is not None:
        on_stage(message)


def _fetch_with_page(
    page: Session,
    url: str,
    *,
    timeout_ms: int,
    max_bytes: int,
    on_stage: StageCallback | None,
) -> PageDocument:
    _stage(on_stage, "Fetching page")
    try:
        result: Any = page.goto(url=url, timeout=timeout_ms, wait_until="domcontentloaded")
    except LightpandaError as error:
        raise FetchError(url, f"navigation failed: {error}") from error

    final_url, title, status = url, None, None
    if isinstance(result, PageResult):
        final_url, title, status = result.url, result.title, result.http_status
    if status is not None and status >= 400:
        raise FetchError(url, f"HTTP {status} error page at {final_url}", http_status=status)

    try:
        page.wait_for_state(state="networkidle", timeout=NETWORK_IDLE_TIMEOUT_MS)
    except LightpandaError as error:
        logger.debug("networkidle not reached for %s: %s", final_url, error)

    markdown, strip_level = _render_markdown(page, url, max_bytes=max_bytes)
    warnings: list[str] = []
    if contains_truncation(markdown):
        warnings.append(f"page truncated at max_bytes={max_bytes}: text beyond that was not read")
    return PageDocument(
        url=url,
        final_url=final_url,
        title=title,
        http_status=status,
        markdown=markdown,
        strip_level=strip_level,
        warnings=warnings,
    )


def _render_markdown(page: Session, url: str, *, max_bytes: int) -> tuple[str, str]:
    last_text, last_level = "", "none"
    for level, strip in STRIP_LEVELS:
        try:
            rendered: Any = page.markdown(strip=strip, max_bytes=max_bytes)
        except LightpandaError as error:
            raise FetchError(url, f"could not render the page as markdown: {error}") from error
        text = rendered if isinstance(rendered, str) else str(rendered)
        last_text, last_level = text, level
        if len(text.strip()) >= MIN_CONTENT_CHARS:
            return text, level
    return last_text, last_level
