"""The ASGI entry point for a host that imports the application (Vercel).

``pyproject.toml`` names ``blog2recipe.asgi:app`` as ``tool.vercel.entrypoint``:
Vercel imports this module and runs the application of ``serve``, reading the
model from ``BLOG2RECIPE_MODEL`` and the provider key from its own variable.
"""

from fastapi import FastAPI

from .extract import configure_lm
from .web import WebSettings, create_app


def build_app() -> FastAPI:
    return create_app(WebSettings(lm=configure_lm()))


app = build_app()
