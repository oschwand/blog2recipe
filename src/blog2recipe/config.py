"""User configuration, read from ``$XDG_CONFIG_HOME/blog2recipe/config.toml``.

The file is optional: every setting has a built-in default, unknown keys are
ignored so an old file never breaks a new release, and the file is only ever
written by ``blog2recipe config init``. Values are merged with the command line in
:func:`apply_config` (command line > environment > file > default).
"""

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, get_args

import click
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from .errors import ConfigError

APP_NAME = "blog2recipe"
CONFIG_FILE_NAME = "config.toml"

OutputFormat = Literal["pretty", "markdown", "json", "jsonl"]
OUTPUT_FORMATS: tuple[str, ...] = get_args(OutputFormat)


class _Section(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LLMConfig(_Section):
    """How to reach the language model; the model string is ``provider/model``."""

    model: str | None = None
    api_base: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    cache: bool = True


class FetchConfig(_Section):
    """How Lightpanda downloads the page."""

    timeout_ms: int = Field(default=15_000, gt=0)
    max_bytes: int = Field(default=300_000, gt=0)
    obey_robots: bool = False


class OutputConfig(_Section):
    """What the command line prints by default."""

    format: OutputFormat = "pretty"
    no_evidence: bool = False


class Config(BaseModel):
    model_config = ConfigDict(extra="ignore")

    llm: LLMConfig = Field(default_factory=LLMConfig)
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)

    _path: Path | None = PrivateAttr(default=None)

    @property
    def path(self) -> Path | None:
        """The file the settings were read from, None when only defaults apply."""

        return self._path


def config_dir() -> Path:
    """``$XDG_CONFIG_HOME/blog2recipe`` (``~/.config/blog2recipe`` by default)."""

    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / APP_NAME


def config_path() -> Path:
    """The configuration file path."""

    return config_dir() / CONFIG_FILE_NAME


def load_config(path: Path | str | None = None) -> Config:
    """Read the configuration; a missing file gives the defaults, a broken one raises."""

    file = Path(path) if path is not None else config_path()
    if not file.is_file():
        return Config()
    try:
        with file.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{file}: invalid TOML ({error})") from error
    except OSError as error:
        raise ConfigError(f"{file}: cannot read the configuration file ({error})") from error
    return _validate(data, file)


def _validate(data: dict[str, Any], file: Path) -> Config:
    try:
        config = Config.model_validate(data)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in error.errors()
        )
        raise ConfigError(f"{file}: {details}") from error
    config._path = file
    return config


def apply_config(ctx: click.Context, values: Mapping[str, object]) -> None:
    """Fill the parameters the user left at their default with values from the file.

    ``values`` maps parameter names to configuration values; ``None`` means the
    configuration has nothing to say. A value given on the command line or through
    the environment always wins: click records its source on the context.
    """

    for name, value in values.items():
        if value is None:
            continue
        if ctx.get_parameter_source(name) is click.core.ParameterSource.DEFAULT:
            ctx.params[name] = value


def write_template(path: Path | str, *, force: bool = False) -> bool:
    """Write the commented configuration template; False when the file already exists."""

    file = Path(path)
    if file.exists() and not force:
        return False
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(CONFIG_TEMPLATE, encoding="utf-8")
    return True


CONFIG_TEMPLATE = """\
# blog2recipe configuration (TOML).
#
# Every key is optional: delete what you do not need. Command line flags and
# BLOG2RECIPE_* environment variables override what is set here.

[llm]
# Model as "provider/model". API keys come from the provider's environment
# variable, e.g. OPENAI_API_KEY or ANTHROPIC_API_KEY.
model = "openai/gpt-4o-mini"
# api_base = "http://localhost:11434/v1"
# Leave temperature and max_tokens unset for OpenAI reasoning models.
# temperature = 0.2
# max_tokens = 4000
# Cache model responses on disk (DSPY_CACHEDIR, ~/.dspy_cache by default).
cache = true

[fetch]
timeout_ms = 15000
max_bytes = 300000
# Enforce robots.txt with Lightpanda. Applies to every request the page makes.
obey_robots = false

[output]
# pretty | markdown | json | jsonl
format = "pretty"
no_evidence = false
"""
