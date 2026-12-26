import tomllib
from pathlib import Path

import click
import pytest

from blog2recipe.config import (
    OUTPUT_FORMATS,
    Config,
    apply_config,
    config_dir,
    config_path,
    load_config,
    write_template,
)
from blog2recipe.errors import ConfigError


def test_defaults_when_file_is_missing(tmp_path: Path):
    config = load_config(tmp_path / "missing.toml")

    assert config == Config()
    assert config.path is None
    assert config.llm.model is None
    assert config.fetch.timeout_ms == 15_000
    assert config.output.format == "pretty"


def test_reads_every_section(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[llm]\nmodel = "anthropic/claude-sonnet-4-6"\ncache = false\napi_base = "http://localhost:8000/v1"\n'
        "\n[fetch]\ntimeout_ms = 2000\nobey_robots = true\n"
        '\n[output]\nformat = "markdown"\nno_evidence = true\n',
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.llm.model == "anthropic/claude-sonnet-4-6"
    assert config.llm.cache is False
    assert config.llm.api_base == "http://localhost:8000/v1"
    assert config.fetch.timeout_ms == 2000
    assert config.fetch.obey_robots is True
    assert config.output.format == "markdown"
    assert config.output.no_evidence is True
    assert config.path == path


def test_unknown_keys_are_ignored(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text('[llm]\nmodel = "x/y"\nfuture_key = 1\n\n[future_section]\na = 2\n', encoding="utf-8")

    assert load_config(path).llm.model == "x/y"


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ('[output]\nformat = "yaml"\n', "output.format"),
        ("[fetch]\ntimeout_ms = 0\n", "fetch.timeout_ms"),
        ("[llm]\ntemperature = \"warm\"\n", "llm.temperature"),
    ],
)
def test_invalid_values_raise_config_error(tmp_path: Path, content: str, fragment: str):
    path = tmp_path / "config.toml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError) as error:
        load_config(path)

    assert fragment in str(error.value)
    assert str(path) in str(error.value)


def test_broken_toml_raises_config_error(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text("[llm\nmodel = \n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(path)


def test_config_path_follows_xdg_config_home(xdg_config: Path):
    assert config_dir() == xdg_config / "blog2recipe"
    assert config_path() == xdg_config / "blog2recipe" / "config.toml"


def test_write_template_creates_file_and_refuses_to_overwrite(tmp_path: Path):
    path = tmp_path / "nested" / "config.toml"

    assert write_template(path) is True

    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["llm"]["model"]
    assert parsed["output"]["format"] in OUTPUT_FORMATS
    assert write_template(path) is False
    assert write_template(path, force=True) is True


def test_apply_config_only_fills_parameters_left_at_default():
    context = click.Context(click.Command("extract"))
    context.params = {"model": None, "format": "pretty", "cache": True}
    context.set_parameter_source("model", click.core.ParameterSource.DEFAULT)
    context.set_parameter_source("format", click.core.ParameterSource.COMMANDLINE)
    context.set_parameter_source("cache", click.core.ParameterSource.ENVIRONMENT)

    apply_config(context, {"model": "config/model", "format": "json", "cache": False, "unknown": 1})

    assert context.params["model"] == "config/model"
    assert context.params["format"] == "pretty"
    assert context.params["cache"] is True
    assert "unknown" not in context.params
