"""The web server: the static interface, the extract API and how it reports the pipeline's errors.

The extractor is replaced by a fake, so these tests need neither Lightpanda nor
a model, except for the last one, which drives the real pipeline through the
worker thread with a scripted model and the fixture HTTP server.
"""

import importlib
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from blog2recipe.errors import ExtractionError, FetchError
from blog2recipe.fetch import fetch_page
from blog2recipe.schema import ExtractionReport
from blog2recipe.web import RETRY_AFTER_S, Extractor, WebSettings, create_app
from tests.fakes import ScriptedLM
from tests.scripting import canned_report, extracted, located

CAKE = "https://blog.example/cake"


@pytest.fixture
def settings() -> WebSettings:
    return WebSettings(lm=ScriptedLM([]))


def _client(settings: WebSettings, extract: Extractor | None = None) -> TestClient:
    return TestClient(create_app(settings, extract=extract))


def test_serves_the_interface_and_its_assets(settings: WebSettings):
    with _client(settings) as client:
        page = client.get("/")
        script = client.get("/static/app.js")
        style = client.get("/static/style.css")
        missing = client.get("/static/nope.js")
        health = client.get("/api/health")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert '<form id="form">' in page.text
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert style.status_code == 200
    assert "css" in style.headers["content-type"]
    assert "@media print" in style.text
    assert missing.status_code == 404
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_extract_returns_the_report_as_json(settings: WebSettings):
    seen: list[str] = []

    def fake(url: str) -> ExtractionReport:
        seen.append(url)
        return canned_report(url)

    with _client(settings, fake) as client:
        response = client.post("/api/extract", json={"url": CAKE})

    assert response.status_code == 200
    assert response.json() == canned_report(CAKE).model_dump(mode="json")
    assert seen == [CAKE]


def test_a_page_without_a_recipe_is_still_a_200(settings: WebSettings):
    def fake(url: str) -> ExtractionReport:
        return ExtractionReport(url=url, warnings=["no recipe found on this page"])

    with _client(settings, fake) as client:
        response = client.post("/api/extract", json={"url": CAKE})

    assert response.status_code == 200
    assert response.json()["recipe"] is None
    assert response.json()["warnings"] == ["no recipe found on this page"]


def test_extractions_run_on_a_single_worker_thread(settings: WebSettings):
    threads: list[int] = []

    def fake(url: str) -> ExtractionReport:
        threads.append(threading.get_ident())
        return canned_report(url)

    with _client(settings, fake) as client:
        for _ in range(2):
            assert client.post("/api/extract", json={"url": CAKE}).status_code == 200

    assert len(threads) == 2
    assert threads[0] == threads[1]
    assert threads[0] != threading.get_ident()


def test_a_page_that_cannot_be_fetched_is_a_422(settings: WebSettings):
    def fake(url: str) -> ExtractionReport:
        raise FetchError(url, "HTTP 404 error page at https://blog.example/cake", http_status=404)

    with _client(settings, fake) as client:
        response = client.post("/api/extract", json={"url": CAKE})

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "fetch", "message": "HTTP 404 error page at https://blog.example/cake", "http_status": 404}
    }


def test_a_model_failure_is_a_500_with_its_hint(settings: WebSettings):
    def fake(url: str) -> ExtractionReport:
        raise ExtractionError("the model provider rejected the credentials", hint="check the provider API key")

    with _client(settings, fake) as client:
        response = client.post("/api/extract", json={"url": CAKE})

    assert response.status_code == 500
    assert response.json()["error"] == {
        "code": "model",
        "message": "the model provider rejected the credentials",
        "hint": "check the provider API key",
    }


@pytest.mark.parametrize("body", [{}, {"url": "ftp://x"}, {"url": "not a url"}])
def test_an_invalid_url_is_a_400(settings: WebSettings, body: dict[str, object]):
    with _client(settings) as client:
        response = client.post("/api/extract", json=body)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation"
    assert response.json()["error"]["message"].startswith("url:")


def test_a_body_that_is_not_json_is_a_400(settings: WebSettings):
    with _client(settings) as client:
        response = client.post("/api/extract", content="garbage", headers={"Content-Type": "application/json"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation"
    assert response.json()["error"]["message"].startswith("body:")


def test_unknown_api_routes_answer_404_and_405(settings: WebSettings):
    with _client(settings) as client:
        assert client.get("/api/nope").status_code == 404
        assert client.get("/api/extract").status_code == 405


def test_a_slow_extraction_gives_up_with_a_504():
    def slow(url: str) -> ExtractionReport:
        time.sleep(0.2)
        return canned_report(url)

    with _client(WebSettings(lm=ScriptedLM([]), request_timeout_s=0.05), slow) as client:
        response = client.post("/api/extract", json={"url": CAKE})

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "timeout"
    assert "0.05" in response.json()["error"]["message"]


def test_a_queue_that_is_full_answers_429():
    started = threading.Event()
    release = threading.Event()

    def blocked(url: str) -> ExtractionReport:
        started.set()
        release.wait(timeout=5)
        return canned_report(url)

    with _client(WebSettings(lm=ScriptedLM([]), max_pending=1), blocked) as client:
        first: dict[str, Any] = {}
        thread = threading.Thread(target=lambda: first.update(response=client.post("/api/extract", json={"url": CAKE})))
        thread.start()
        try:
            assert started.wait(timeout=5)
            second = client.post("/api/extract", json={"url": CAKE})
        finally:
            release.set()
            thread.join(timeout=5)

    assert second.status_code == 429
    assert second.headers["Retry-After"] == str(RETRY_AFTER_S)
    assert first["response"].status_code == 200


def test_the_entry_point_named_in_pyproject_is_a_fastapi_app():
    root = Path(__file__).parent.parent
    entrypoint = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["vercel"]["entrypoint"]
    module, _, variable = entrypoint.partition(":")

    assert (root / Path(*module.split(".")).with_suffix(".py")).is_file()
    assert isinstance(getattr(importlib.import_module(module), variable), FastAPI)


def test_the_real_pipeline_runs_through_the_worker(http_server: str):
    url = f"{http_server}/recipe_blog.html"
    document = fetch_page(url)
    lm = ScriptedLM([located(document.markdown, "Ingredients", "Instructions"), extracted()])

    with _client(WebSettings(lm=lm)) as client:
        response = client.post("/api/extract", json={"url": url})

    assert response.status_code == 200
    report = response.json()
    assert report["url"] == url
    assert report["recipe"]["title"] == "Grandma's chocolate cake"
    assert [ingredient["text"] for ingredient in report["recipe"]["ingredients"]] == ["200 g dark chocolate", "100 g butter, softened"]
    assert report["stats"]["kept_items"] == 4
