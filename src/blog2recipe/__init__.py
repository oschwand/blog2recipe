"""blog2recipe: turn recipe blog posts into grounded lists of ingredients and instructions.

Every line of a recipe produced here is cut from a sentence of the page, and the
sentence travels with it. Start with :func:`extract_recipe` or the ``blog2recipe``
command defined in :mod:`blog2recipe.cli`.
"""

from .config import load_config
from .pipeline import extract_recipe
from .schema import ExtractionReport, Ingredient, Instruction, Recipe

__all__ = [
    "ExtractionReport",
    "Ingredient",
    "Instruction",
    "Recipe",
    "extract_recipe",
    "load_config",
    "main",
]


def main() -> None:
    """Console script entry point."""
    from .cli import cli

    cli(prog_name="blog2recipe")
