"""Pydantic models shared by the extractor, the renderer and the command line."""

from pydantic import BaseModel, Field


class RecipeLine(BaseModel):
    """One line of a recipe: the trimmed sentence and the verbatim quote backing it.

    ``text`` is what the reader cooks from: the author's sentence with the useless
    parts removed. ``evidence`` is that sentence exactly as it appears on the page,
    so anyone can check the line against its source.
    """

    text: str
    evidence: str


class Ingredient(RecipeLine):
    """An ingredient line, with the quantity, unit and name when they are explicit."""

    quantity: str | None = None
    unit: str | None = None
    name: str | None = None


class Instruction(RecipeLine):
    """A step of the method; ``step`` is assigned by the pipeline, starting at 1."""

    step: int | None = None


class Recipe(BaseModel):
    title: str | None = None
    url: str
    servings: str | None = None
    ingredients: list[Ingredient] = Field(default_factory=list)
    instructions: list[Instruction] = Field(default_factory=list)


class PageDocument(BaseModel):
    """A page as fetched by Lightpanda: the markdown is the reference text."""

    url: str
    final_url: str
    title: str | None = None
    http_status: int | None = None
    markdown: str
    strip_level: str = "none"
    warnings: list[str] = Field(default_factory=list)


class ExtractionStats(BaseModel):
    """Counters that tell how much of the page and of the model output was kept."""

    page_chars: int = 0
    blocks: int = 0
    recipe_block_ids: list[int] = Field(default_factory=list)
    raw_items: int = 0
    repaired_items: int = 0
    dropped_items: int = 0
    kept_items: int = 0
    strip_level: str | None = None


class ExtractionReport(BaseModel):
    """Everything the pipeline knows about one page."""

    url: str
    recipe: Recipe | None = None
    warnings: list[str] = Field(default_factory=list)
    stats: ExtractionStats = Field(default_factory=ExtractionStats)
