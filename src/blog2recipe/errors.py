"""Errors raised by blog2recipe.

They carry no click or rich dependency; the command line maps them to its own
exit codes and presentation.
"""


class Blog2RecipeError(Exception):
    """Base class for every error raised by blog2recipe."""


class FetchError(Blog2RecipeError):
    """The page could not be downloaded or rendered."""

    url: str
    http_status: int | None

    def __init__(self, url: str, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.http_status = http_status


class NoRecipeFound(Blog2RecipeError):
    """The page holds no recipe, or nothing survived the grounding checks."""

    url: str

    def __init__(self, url: str, message: str = "no recipe found on this page") -> None:
        super().__init__(message)
        self.url = url


class ExtractionError(Blog2RecipeError):
    """The language model pipeline failed: configuration, authentication, transport."""

    hint: str | None

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


class ConfigError(Blog2RecipeError):
    """The configuration file could not be read or is not valid."""
