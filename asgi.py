"""Vercel's entry point: ``[tool.vercel]`` in ``pyproject.toml`` names ``asgi:app``.

Vercel resolves the module to a file of the repository, so it cannot name the
installed package. This builds the application of ``blog2recipe serve``, reading
the model from ``BLOG2RECIPE_MODEL`` and the provider key from its own variable.
"""

from blog2recipe.extract import configure_lm
from blog2recipe.web import WebSettings, create_app

app = create_app(WebSettings(lm=configure_lm()))
