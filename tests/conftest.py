"""Shared fixtures: a local HTTP server for the HTML pages, an isolated XDG directory, a scripted LM."""

import http.server
import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import dspy
import pytest
from click.testing import CliRunner

from tests.fakes import ScriptedLM

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class FixtureHandler(http.server.SimpleHTTPRequestHandler):
    """Serve ``tests/fixtures`` without logging every request."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


@pytest.fixture(scope="session")
def http_server() -> Iterator[str]:
    """Base URL of a local server serving ``tests/fixtures`` on a free port."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, name="fixtures-http", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def xdg_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``XDG_CONFIG_HOME`` at an empty temporary directory and return it."""

    base = tmp_path / "xdg-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(base))
    return base


@pytest.fixture
def configure_lm() -> Iterator[Callable[..., ScriptedLM]]:
    """Make DSPy use a scripted LM built from canned completions; restore the previous one after."""

    previous = dspy.settings.lm

    def set_lm(*completions: str) -> ScriptedLM:
        lm = ScriptedLM(list(completions))
        dspy.configure(lm=lm)
        return lm

    yield set_lm
    dspy.configure(lm=previous)


@pytest.fixture(autouse=True)
def quiet_package_logging() -> Iterator[None]:
    """Keep the package's debug logs out of the test output."""

    for name in ("blog2recipe", "dspy", "lightpanda"):
        logging.getLogger(name).setLevel(logging.WARNING)
    yield
