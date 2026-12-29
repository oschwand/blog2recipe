"""The command line: click for the arguments, rich for the output.

``blog2recipe URL`` and ``blog2recipe extract URL`` do the same thing: the root
group routes an unknown first argument to ``extract``. ``blog2recipe serve`` runs
the web interface and the JSON API defined in :mod:`blog2recipe.web`. Settings
come from the command line, then the ``BLOG2RECIPE_*`` environment, then the
configuration file under ``$XDG_CONFIG_HOME``, then the built-in defaults.

Exit codes: 0 success · 1 unexpected error (or a busy port for ``serve``) · 2
usage · 3 the page could not be fetched · 4 no recipe found · 5 language model
configuration or call failure · 6 configuration file error.
"""

from __future__ import annotations

import json
import logging
from contextlib import nullcontext
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, IO

import click
from lightpanda import Browser
from rich.console import Console
from rich.logging import RichHandler
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.text import Text

from .config import OUTPUT_FORMATS, Config, apply_config, config_path as find_config_path, load_config, write_template
from .errors import ConfigError, ExtractionError, FetchError
from .extract import DEFAULT_MODEL, MODEL_ENV_VAR, configure_lm
from .fetch import DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT_MS, StageCallback
from .pipeline import extract_recipe
from .render import print_pretty, to_json, to_jsonl, to_markdown
from .schema import ExtractionReport
from .web import DEFAULT_HOST, DEFAULT_PORT, DEFAULT_REQUEST_TIMEOUT_S, WebSettings, create_app, serve as web_serve

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_USAGE = 2
EXIT_FETCH = 3
EXIT_NO_RECIPE = 4
EXIT_LM = 5
EXIT_CONFIG = 6

ENV_PREFIX = "BLOG2RECIPE"


class CliError(click.ClickException):
    """A click error rendered with rich, with an optional hint."""

    exit_code = EXIT_UNEXPECTED

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint

    def show(self, file: IO[Any] | None = None) -> None:
        console = Console(stderr=True)
        console.print(Text.assemble(("Error: ", "bold red"), Text(self.message)), soft_wrap=True)
        if self.hint:
            console.print(Text(f"Hint: {self.hint}", style="dim"), soft_wrap=True)


class ConfigCliError(CliError):
    """The configuration file could not be read."""

    exit_code = EXIT_CONFIG


class LMCliError(CliError):
    """The language model is misconfigured or its call failed."""

    exit_code = EXIT_LM


class DefaultCommandGroup(click.Group):
    """A group whose first argument, when it names no command, goes to the default command."""

    def __init__(self, *args: Any, default_command: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.default_command = default_command

    def resolve_command(self, ctx: click.Context, args: list[str]) -> tuple[str | None, click.Command | None, list[str]]:
        try:
            return super().resolve_command(ctx, args)
        except click.NoSuchCommand:
            command = self.get_command(ctx, self.default_command) if self.default_command else None
            if command is None:
                raise
            return self.default_command, command, args


@dataclass(frozen=True)
class Source:
    """A page to process: a URL to fetch, or a file to read."""

    value: str
    from_file: bool = False


def _opt(*args: Any, name: str, **kwargs: Any) -> Any:
    """An option that can also be set through ``BLOG2RECIPE_<NAME>``."""

    return click.option(*args, envvar=f"{ENV_PREFIX}_{name.upper()}", show_envvar=True, **kwargs)


def _config_values(config: Config) -> dict[str, object]:
    return {
        "model": config.llm.model,
        "api_base": config.llm.api_base,
        "temperature": config.llm.temperature,
        "max_tokens": config.llm.max_tokens,
        "cache": config.llm.cache,
        "timeout_ms": config.fetch.timeout_ms,
        "max_bytes": config.fetch.max_bytes,
        "obey_robots": config.fetch.obey_robots,
        "fmt": config.output.format,
        "evidence": not config.output.no_evidence,
    }


def _setup_logging(verbose: int, no_color: bool) -> None:
    level = "DEBUG" if verbose >= 2 else "INFO" if verbose == 1 else "WARNING"
    handler = RichHandler(
        console=Console(stderr=True, no_color=no_color or None),
        rich_tracebacks=True,
        show_path=verbose >= 2,
        markup=False,
    )
    for name in ("blog2recipe", "dspy", "lightpanda"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False


@click.group(cls=DefaultCommandGroup, default_command="extract", invoke_without_command=True, no_args_is_help=True)
@click.version_option(version("blog2recipe"), prog_name="blog2recipe")
def cli() -> None:
    """Turn recipe blog posts into grounded lists of ingredients and instructions."""


@cli.command(name="extract")
@click.argument("urls", nargs=-1)
@_opt("--input", "inputs", name="input", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Read this saved markdown or text page instead of fetching a URL (repeatable).")
@_opt("--model", name="model", default=None, help=f"Model as provider/model (default: {DEFAULT_MODEL}, {ENV_PREFIX}_MODEL, or the configuration file).")
@_opt("--api-base", name="api_base", default=None, help="API base URL of the model provider.")
@_opt("--temperature", name="temperature", type=float, default=None, help="Sampling temperature; leave unset for OpenAI reasoning models.")
@_opt("--max-tokens", name="max_tokens", type=int, default=None, help="Maximum number of tokens generated per call.")
@_opt("--cache/--no-cache", name="cache", default=True, show_default=True, help="Cache model responses on disk.")
@_opt("--format", "fmt", name="format", type=click.Choice(OUTPUT_FORMATS), default="pretty", show_default=True, help="Output format.")
@_opt("--output", "output_file", name="output", type=click.File("w", encoding="utf-8"), default="-", show_default=True, help="Write to this file instead of stdout.")
@_opt("--evidence/--no-evidence", "evidence", name="evidence", default=True, show_default=True, help="Show the sentence backing each line.")
@_opt("--timeout-ms", name="timeout_ms", type=click.IntRange(min=1), default=DEFAULT_TIMEOUT_MS, show_default=True, help="Navigation timeout per page.")
@_opt("--max-bytes", name="max_bytes", type=click.IntRange(min=1_000), default=DEFAULT_MAX_BYTES, show_default=True, help="Read at most this many bytes of a page.")
@_opt("--obey-robots/--ignore-robots", name="obey_robots", default=False, show_default=True, help="Enforce robots.txt with Lightpanda.")
@_opt("--debug-dir", name="debug_dir", type=click.Path(file_okay=False, path_type=Path), default=None, help="Save the page text, blocks, prompts and report there.")
@_opt("--config-path", "config_path", name="config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Read the configuration from this file instead of the XDG location.")
@_opt("-v", "--verbose", name="verbose", count=True, help="Log more: -v info, -vv debug.")
@_opt("-q", "--quiet", name="quiet", is_flag=True, help="No progress display and no warnings on stderr.")
@_opt("--width", name="width", type=click.IntRange(min=20), default=None, help="Terminal width for the pretty format.")
@_opt("--no-color", name="no_color", is_flag=True, help="Disable colors.")
@click.pass_context
def extract(
    ctx: click.Context,
    urls: tuple[str, ...],
    inputs: tuple[Path, ...],
    model: str | None,
    api_base: str | None,
    temperature: float | None,
    max_tokens: int | None,
    cache: bool,
    fmt: str,
    output_file: IO[str],
    evidence: bool,
    timeout_ms: int,
    max_bytes: int,
    obey_robots: bool,
    debug_dir: Path | None,
    config_path: Path | None,
    verbose: int,
    quiet: bool,
    width: int | None,
    no_color: bool,
) -> None:
    """Fetch recipe pages and print their ingredients and instructions.

    Every line of the output is cut from a sentence of the page; the sentence
    is shown next to it unless --no-evidence is given.
    """

    try:
        config = load_config(config_path)
    except ConfigError as error:
        raise ConfigCliError(str(error), hint="fix the file, or pass --config-path") from error
    apply_config(ctx, _config_values(config))
    model = ctx.params["model"]
    api_base = ctx.params["api_base"]
    temperature = ctx.params["temperature"]
    max_tokens = ctx.params["max_tokens"]
    cache = ctx.params["cache"]
    timeout_ms = ctx.params["timeout_ms"]
    max_bytes = ctx.params["max_bytes"]
    obey_robots = ctx.params["obey_robots"]
    fmt = ctx.params["fmt"]
    evidence = ctx.params["evidence"]

    sources = [Source(url) for url in urls] + [Source(str(path), from_file=True) for path in inputs]
    if not sources:
        raise click.UsageError("give at least one URL, or --input FILE.")

    _setup_logging(verbose, no_color)
    errors = Console(stderr=True, no_color=no_color or None, quiet=quiet)
    out = Console(file=output_file, width=width, no_color=no_color or None)

    injected = ctx.obj if isinstance(ctx.obj, dict) else {}
    lm = injected.get("lm")
    if lm is None:
        try:
            lm = configure_lm(model, api_base=api_base, temperature=temperature, max_tokens=max_tokens, cache=cache)
        except ExtractionError as error:
            raise LMCliError(str(error), hint=error.hint) from error

    browser: Browser | None = injected.get("browser")
    progress = (
        None
        if quiet or not errors.is_terminal
        else Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=errors, transient=True)
    )
    worst = EXIT_OK
    reports: list[ExtractionReport] = []

    with progress if progress is not None else nullcontext():
        on_stage: StageCallback | None = None
        if progress is not None:
            task_id = progress.add_task("Starting")

            def update_stage(message: str, _progress: Progress = progress, _task_id: Any = task_id) -> None:
                _progress.update(_task_id, description=message)

            on_stage = update_stage
        for index, source in enumerate(sources):
            if index and fmt == "pretty":
                out.print()
            try:
                report = extract_recipe(
                    source.value,
                    lm=lm,
                    browser=browser,
                    from_file=source.from_file,
                    timeout_ms=timeout_ms,
                    max_bytes=max_bytes,
                    obey_robots=obey_robots,
                    verbose=verbose >= 2,
                    debug_dir=debug_dir,
                    on_stage=on_stage,
                )
            except FetchError as error:
                errors.print(Text(f"Could not fetch {source.value}: {error}", style="bold red"))
                worst = max(worst, EXIT_FETCH)
                continue
            except ExtractionError as error:
                raise LMCliError(str(error), hint=error.hint) from error

            reports.append(report)
            if fmt == "pretty":
                print_pretty(report, out, include_evidence=evidence)
            elif fmt == "markdown":
                click.echo(to_markdown(report, include_evidence=evidence), file=output_file)
            elif fmt in ("json", "jsonl") and not quiet:
                for warning in report.warnings:
                    errors.print(Text(f"Warning ({source.value}): {warning}", style="yellow"))
            if report.recipe is None:
                worst = max(worst, EXIT_NO_RECIPE)

    if fmt == "json":
        click.echo(to_json(reports), file=output_file)
    elif fmt == "jsonl":
        click.echo(to_jsonl(reports), file=output_file)
    if output_file.name != "-":
        output_file.close()
    raise click.exceptions.Exit(worst)


@cli.command(name="serve")
@_opt("--host", name="host", default=DEFAULT_HOST, show_default=True, help="Address to bind the web server to.")
@_opt("--port", name="port", type=click.IntRange(min=1, max=65535), default=DEFAULT_PORT, show_default=True, help="Port to bind the web server to.")
@_opt("--timeout-s", name="timeout_s", type=click.FloatRange(min=1), default=DEFAULT_REQUEST_TIMEOUT_S, show_default=True, help="Answer 504 when one extraction takes longer than this many seconds.")
@_opt("--model", name="model", default=None, help=f"Model as provider/model (default: {DEFAULT_MODEL}, {ENV_PREFIX}_MODEL, or the configuration file).")
@_opt("--api-base", name="api_base", default=None, help="API base URL of the model provider.")
@_opt("--temperature", name="temperature", type=float, default=None, help="Sampling temperature; leave unset for OpenAI reasoning models.")
@_opt("--max-tokens", name="max_tokens", type=int, default=None, help="Maximum number of tokens generated per call.")
@_opt("--cache/--no-cache", name="cache", default=True, show_default=True, help="Cache model responses on disk.")
@_opt("--config-path", "config_path", name="config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Read the configuration from this file instead of the XDG location.")
@_opt("-v", "--verbose", name="verbose", count=True, help="Log more: -v info, -vv debug.")
@click.pass_context
def serve(
    ctx: click.Context,
    host: str,
    port: int,
    timeout_s: float,
    model: str | None,
    api_base: str | None,
    temperature: float | None,
    max_tokens: int | None,
    cache: bool,
    config_path: Path | None,
    verbose: int,
) -> None:
    """Serve the web interface and the JSON API (POST /api/extract) until interrupted.

    One extraction runs at a time, on a single worker thread; the interface
    lives at http://host:port and the API documentation at /docs.
    """

    try:
        config = load_config(config_path)
    except ConfigError as error:
        raise ConfigCliError(str(error), hint="fix the file, or pass --config-path") from error
    apply_config(ctx, {name: value for name, value in _config_values(config).items() if name in ctx.params})

    _setup_logging(verbose, no_color=False)
    injected = ctx.obj if isinstance(ctx.obj, dict) else {}
    lm = injected.get("lm")
    if lm is None:
        try:
            lm = configure_lm(
                ctx.params["model"],
                api_base=ctx.params["api_base"],
                temperature=ctx.params["temperature"],
                max_tokens=ctx.params["max_tokens"],
                cache=ctx.params["cache"],
            )
        except ExtractionError as error:
            raise LMCliError(str(error), hint=error.hint) from error

    settings = WebSettings(
        lm=lm,
        timeout_ms=config.fetch.timeout_ms,
        max_bytes=config.fetch.max_bytes,
        obey_robots=config.fetch.obey_robots,
        request_timeout_s=timeout_s,
    )
    click.echo(f"blog2recipe web interface on http://{host}:{port} (Ctrl+C to stop)", err=True)
    try:
        web_serve(create_app(settings), host=host, port=port)
    except SystemExit as error:
        raise click.exceptions.Exit(EXIT_OK if error.code in (None, 0) else EXIT_UNEXPECTED) from None


@cli.group(name="config")
def config() -> None:
    """Show or create the configuration file."""


@config.command("show")
@_opt("--config-path", "config_path", name="config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Read the configuration from this file instead of the XDG location.")
def config_show(config_path: Path | None) -> None:
    """Print the configuration file location and the settings it provides."""

    try:
        loaded = load_config(config_path)
    except ConfigError as error:
        raise ConfigCliError(str(error)) from error
    console = Console()
    location = loaded.path if loaded.path is not None else find_config_path()
    console.print(Text(f"Configuration file: {location}", style="bold"), soft_wrap=True)
    if loaded.path is None:
        console.print(
            Text("Not found: the built-in defaults apply. Create it with `blog2recipe config init`.", style="dim"),
            soft_wrap=True,
        )
    click.echo(json.dumps(loaded.model_dump(mode="json"), ensure_ascii=False, indent=2))


@config.command("init")
@click.option("--force", is_flag=True, help="Overwrite an existing file.")
def config_init(force: bool) -> None:
    """Write a commented configuration template to its XDG location."""

    target = find_config_path()
    try:
        created = write_template(target, force=force)
    except OSError as error:
        raise CliError(f"could not write {target}: {error}") from error
    if not created:
        raise CliError(f"{target} already exists (use --force to overwrite)")
    click.echo(f"Created {target}")


__all__ = [
    "EXIT_CONFIG",
    "EXIT_FETCH",
    "EXIT_LM",
    "EXIT_NO_RECIPE",
    "EXIT_OK",
    "EXIT_UNEXPECTED",
    "EXIT_USAGE",
    "cli",
    "extract",
    "serve",
]
