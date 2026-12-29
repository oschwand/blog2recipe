"""Orchestrate one page: fetch it (or read a saved copy), extract the recipe, report."""

import logging
from pathlib import Path
from typing import cast

import dspy
from lightpanda import Browser

from .extract import RecipeExtractor, configure_lm
from .fetch import DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT_MS, StageCallback, fetch_page
from .schema import ExtractionReport
from .text import format_block_previews, split_blocks

logger = logging.getLogger(__name__)

INPUT_STRIP_LEVEL = "input"


def extract_recipe(
    source: str,
    *,
    lm: dspy.BaseLM | None = None,
    model: str | None = None,
    browser: Browser | None = None,
    from_file: bool = False,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    obey_robots: bool = False,
    verbose: bool = False,
    debug_dir: Path | str | None = None,
    on_stage: StageCallback | None = None,
) -> ExtractionReport:
    """Turn a URL into a report, or a saved markdown page with ``from_file=True``.

    The language model is ``lm``, else one built from ``model`` with
    :func:`configure_lm`; either way it is active for the duration of the call,
    through ``dspy.context`` rather than ``dspy.configure`` because only the
    thread that first configured DSPy may call ``configure`` again, and this
    function also runs from a server's worker thread.
    ``debug_dir`` receives the page text, the block previews, the report and the
    prompts sent to the model.
    """

    active_lm = lm if lm is not None else configure_lm(model)
    with dspy.context(lm=active_lm):
        if from_file:
            page_text = Path(source).read_text(encoding="utf-8")
            title_hint = None
            strip_level = INPUT_STRIP_LEVEL
            warnings: list[str] = []
        else:
            document = fetch_page(
                source,
                browser=browser,
                timeout_ms=timeout_ms,
                max_bytes=max_bytes,
                obey_robots=obey_robots,
                verbose=verbose,
                on_stage=on_stage,
            )
            page_text = document.markdown
            title_hint = document.title
            strip_level = document.strip_level
            warnings = list(document.warnings)

        debug = DebugDirectory(debug_dir) if debug_dir is not None else None
        if debug is not None:
            debug.write("page.md", page_text)
            debug.write("blocks.txt", format_block_previews(split_blocks(page_text)))

        extractor = RecipeExtractor()
        # dspy types Module.__call__ as returning a Prediction; our forward returns the report.
        report = cast(ExtractionReport, cast(object, extractor(page_text, url=source, title_hint=title_hint, on_stage=on_stage)))
        report.warnings = warnings + report.warnings
        report.stats.strip_level = strip_level

        if debug is not None:
            debug.write("report.json", report.model_dump_json(indent=2))
            debug.write_history()
        return report


class DebugDirectory:
    """Collect what the pipeline saw, for ``--debug-dir``."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)

    def write(self, name: str, text: str) -> None:
        (self.path / name).write_text(text, encoding="utf-8")

    def write_history(self) -> None:
        with (self.path / "history.txt").open("w", encoding="utf-8") as handle:
            dspy.inspect_history(n=10_000, file=handle)
