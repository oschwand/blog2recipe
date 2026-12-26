import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import blog2recipe.cli as cli_module
from blog2recipe.cli import EXIT_FETCH, EXIT_LM, EXIT_NO_RECIPE, EXIT_OK, EXIT_UNEXPECTED, EXIT_USAGE, EXIT_CONFIG, cli
from blog2recipe.config import config_path
from blog2recipe.errors import ExtractionError, FetchError
from blog2recipe.schema import ExtractionReport, ExtractionStats, Ingredient, Instruction, Recipe
from tests.fakes import ScriptedLM
from tests.scripting import PAGE, happy_path, located


def _canned_report(url: str = "https://blog.example/cake") -> ExtractionReport:
    return ExtractionReport(
        url=url,
        recipe=Recipe(
            title="Grandma's chocolate cake",
            url=url,
            ingredients=[Ingredient(text="200 g dark chocolate", evidence="200g dark chocolate (the good stuff, 70%)")],
            instructions=[Instruction(step=1, text="Preheat your oven to 180°C.", evidence="Preheat your oven to 180°C.")],
        ),
        stats=ExtractionStats(blocks=5, recipe_block_ids=[1, 2], raw_items=2, kept_items=2),
    )


@pytest.fixture
def page_file(tmp_path: Path) -> Path:
    path = tmp_path / "page.md"
    path.write_text(PAGE, encoding="utf-8")
    return path


@pytest.fixture
def scripted(runner: CliRunner, configure_lm: Callable[..., ScriptedLM]) -> Callable[..., Any]:
    """Invoke the command with a scripted LM holding ``pages`` happy-path answer sets."""

    def run(*arguments: str, pages: int = 1) -> Any:
        lm = configure_lm(*happy_path() * pages)
        return runner.invoke(cli, list(arguments), obj={"lm": lm}, catch_exceptions=False)

    return run


def test_extract_from_a_file_prints_json_on_stdout_only(scripted: Callable[..., Any], page_file: Path):
    result = scripted("extract", "--input", str(page_file), "--format", "json")

    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["url"] == str(page_file)
    assert payload["recipe"]["title"] == "Grandma's chocolate cake"
    assert [ingredient["text"] for ingredient in payload["recipe"]["ingredients"]] == [
        "200 g dark chocolate",
        "100 g butter, softened",
    ]
    assert payload["recipe"]["instructions"][0]["step"] == 1
    assert payload["stats"]["kept_items"] == 4
    assert payload["stats"]["strip_level"] == "input"
    assert result.stderr == ""


def test_extract_prints_markdown(scripted: Callable[..., Any], page_file: Path):
    result = scripted("extract", "--input", str(page_file), "--format", "markdown", "--no-evidence")

    assert result.exit_code == EXIT_OK
    assert "# Grandma's chocolate cake" in result.stdout
    assert "## Ingredients" in result.stdout
    assert "- 200 g dark chocolate" in result.stdout
    assert "1. Preheat your oven to 180°C." in result.stdout
    assert "## Sources" not in result.stdout


def test_extract_prints_pretty_tables_by_default(scripted: Callable[..., Any], page_file: Path):
    result = scripted("extract", "--input", str(page_file), "--width", "100")

    assert result.exit_code == EXIT_OK
    assert "Grandma's chocolate cake" in result.stdout
    assert "Ingredients" in result.stdout
    assert "Instructions" in result.stdout
    assert "Evidence" in result.stdout
    assert "200 g dark chocolate" in result.stdout
    assert "the good stuff, 70%" in result.stdout


def test_extract_writes_json_lines_for_several_pages(scripted: Callable[..., Any], page_file: Path):
    result = scripted("extract", "--input", str(page_file), "--input", str(page_file), "--format", "jsonl", "-q", pages=2)

    assert result.exit_code == EXIT_OK
    lines = result.stdout.strip().splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["recipe"]["title"] == "Grandma's chocolate cake" for line in lines)


def test_extract_exits_4_when_no_recipe_is_found(configure_lm: Callable[..., ScriptedLM], runner: CliRunner, page_file: Path):
    lm = configure_lm(located(has_recipe=False))

    result = runner.invoke(cli, ["extract", "--input", str(page_file), "--format", "json"], obj={"lm": lm}, catch_exceptions=False)

    assert result.exit_code == EXIT_NO_RECIPE
    assert json.loads(result.stdout)["recipe"] is None


def test_extract_exits_2_without_a_page(runner: CliRunner):
    result = runner.invoke(cli, ["extract"])

    assert result.exit_code == EXIT_USAGE
    assert "at least one URL" in result.stderr


def test_extract_exits_3_when_the_page_cannot_be_fetched(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, configure_lm: Callable[..., ScriptedLM]
):
    lm = configure_lm()
    monkeypatch.setattr(cli_module, "extract_recipe", lambda *args, **kwargs: (_ for _ in ()).throw(FetchError("https://x", "HTTP 404", http_status=404)))

    result = runner.invoke(cli, ["extract", "https://x", "--format", "json"], obj={"lm": lm}, catch_exceptions=False)

    assert result.exit_code == EXIT_FETCH
    assert "Could not fetch https://x" in result.stderr
    assert json.loads(result.stdout) == []


def test_extract_exits_5_when_the_model_fails(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, configure_lm: Callable[..., ScriptedLM]
):
    lm = configure_lm()
    monkeypatch.setattr(
        cli_module, "extract_recipe", lambda *args, **kwargs: (_ for _ in ()).throw(ExtractionError("bad key", hint="set OPENAI_API_KEY"))
    )

    result = runner.invoke(cli, ["extract", "https://x"], obj={"lm": lm}, catch_exceptions=False)

    assert result.exit_code == EXIT_LM
    assert "Error: bad key" in result.stderr
    assert "Hint: set OPENAI_API_KEY" in result.stderr


def test_a_bare_url_is_routed_to_extract(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, configure_lm: Callable[..., ScriptedLM]
):
    lm = configure_lm()
    seen: list[str] = []

    def fake_extract(source: str, **kwargs: Any) -> ExtractionReport:
        seen.append(source)
        return _canned_report(source)

    monkeypatch.setattr(cli_module, "extract_recipe", fake_extract)

    result = runner.invoke(cli, ["https://blog.example/cake", "--format", "json"], obj={"lm": lm}, catch_exceptions=False)

    assert result.exit_code == EXIT_OK
    assert seen == ["https://blog.example/cake"]
    assert json.loads(result.stdout)["url"] == "https://blog.example/cake"


def test_fetch_failure_on_one_page_does_not_stop_the_others(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, configure_lm: Callable[..., ScriptedLM]
):
    lm = configure_lm()

    def fake_extract(source: str, **kwargs: Any) -> ExtractionReport:
        if source.endswith("missing"):
            raise FetchError(source, "HTTP 404", http_status=404)
        return _canned_report(source)

    monkeypatch.setattr(cli_module, "extract_recipe", fake_extract)

    result = runner.invoke(
        cli, ["extract", "https://blog.example/missing", "https://blog.example/cake", "--format", "jsonl"],
        obj={"lm": lm},
        catch_exceptions=False,
    )

    assert result.exit_code == EXIT_FETCH
    assert len(result.stdout.strip().splitlines()) == 1


def test_debug_dir_collects_the_pipeline_artifacts(scripted: Callable[..., Any], page_file: Path, tmp_path: Path):
    debug_dir = tmp_path / "debug"

    result = scripted("extract", "--input", str(page_file), "--format", "json", "--debug-dir", str(debug_dir))

    assert result.exit_code == EXIT_OK
    assert (debug_dir / "page.md").read_text(encoding="utf-8") == PAGE
    assert "[b1] ## Ingredients" in (debug_dir / "blocks.txt").read_text(encoding="utf-8")
    assert json.loads((debug_dir / "report.json").read_text(encoding="utf-8"))["recipe"]["title"] == "Grandma's chocolate cake"
    assert "Ingredients" in (debug_dir / "history.txt").read_text(encoding="utf-8")


def test_config_file_fills_options_left_at_their_default(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, xdg_config: Path, configure_lm: Callable[..., ScriptedLM]
):
    config_file = xdg_config / "blog2recipe" / "config.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text('[llm]\nmodel = "config/model"\n\n[output]\nformat = "markdown"\nno_evidence = true\n', encoding="utf-8")
    monkeypatch.setattr(cli_module, "extract_recipe", lambda source, **kwargs: _canned_report(source))
    captured: list[str | None] = []

    def fake_configure_lm(model: str | None = None, **kwargs: Any) -> ScriptedLM:
        captured.append(model)
        return configure_lm()

    monkeypatch.setattr(cli_module, "configure_lm", fake_configure_lm)

    result = runner.invoke(cli, ["extract", "https://blog.example/cake"], catch_exceptions=False)

    assert result.exit_code == EXIT_OK
    assert captured == ["config/model"]
    assert "## Ingredients" in result.stdout
    assert "## Sources" not in result.stdout


def test_model_precedence_is_cli_then_environment_then_file(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, xdg_config: Path, configure_lm: Callable[..., ScriptedLM]
):
    config_file = xdg_config / "blog2recipe" / "config.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text('[llm]\nmodel = "config/model"\n', encoding="utf-8")
    monkeypatch.setattr(cli_module, "extract_recipe", lambda source, **kwargs: _canned_report(source))
    captured: list[str | None] = []

    def fake_configure_lm(model: str | None = None, **kwargs: Any) -> ScriptedLM:
        captured.append(model)
        return configure_lm()

    monkeypatch.setattr(cli_module, "configure_lm", fake_configure_lm)

    for arguments, expected in [
        ([], "config/model"),
        ([], "env/model"),
        (["--model", "cli/model"], "cli/model"),
    ]:
        if expected == "env/model":
            monkeypatch.setenv("BLOG2RECIPE_MODEL", "env/model")
        result = runner.invoke(cli, ["extract", "https://blog.example/cake", *arguments], catch_exceptions=False)
        assert result.exit_code == EXIT_OK

    assert captured == ["config/model", "env/model", "cli/model"]


def test_broken_config_file_exits_6(runner: CliRunner, xdg_config: Path):
    config_file = xdg_config / "blog2recipe" / "config.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text("[llm\nmodel = \n", encoding="utf-8")

    result = runner.invoke(cli, ["extract", "https://blog.example/cake"], catch_exceptions=False)

    assert result.exit_code == EXIT_CONFIG
    assert "invalid TOML" in result.stderr


def test_config_init_creates_the_file_in_the_xdg_directory(runner: CliRunner, xdg_config: Path):
    assert config_path() == xdg_config / "blog2recipe" / "config.toml"

    created = runner.invoke(cli, ["config", "init"], catch_exceptions=False)
    assert created.exit_code == EXIT_OK
    assert config_path().is_file()

    again = runner.invoke(cli, ["config", "init"], catch_exceptions=False)
    assert again.exit_code == EXIT_UNEXPECTED
    assert "already exists" in again.stderr

    forced = runner.invoke(cli, ["config", "init", "--force"], catch_exceptions=False)
    assert forced.exit_code == EXIT_OK


def test_config_show_prints_the_location_and_settings(runner: CliRunner, xdg_config: Path):
    config_path().parent.mkdir(parents=True)
    config_path().write_text('[llm]\nmodel = "config/model"\n', encoding="utf-8")

    result = runner.invoke(cli, ["config", "show"], catch_exceptions=False)

    assert result.exit_code == EXIT_OK
    assert str(config_path()) in result.stdout
    assert '"config/model"' in result.stdout


def test_help_still_works_without_a_subcommand(runner: CliRunner):
    result = runner.invoke(cli, ["--help"])

    assert result.exit_code == EXIT_OK
    assert "extract" in result.stdout
    assert "config" in result.stdout


def test_config_show_without_a_file_points_at_the_default_location(runner: CliRunner, xdg_config: Path):
    result = runner.invoke(cli, ["config", "show"], catch_exceptions=False)

    assert result.exit_code == EXIT_OK
    assert str(config_path()) in result.stdout
    assert "Not found" in result.stdout
    assert '"model": null' in result.stdout
