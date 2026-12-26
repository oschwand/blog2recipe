"""DSPy signatures and the RecipeExtractor module.

Two model calls do the work. The first sees one cheap preview per block and says
which blocks hold the recipe, which is what keeps reader comments out. The second
sees only those blocks and returns the lines, each with the verbatim sentence it
was cut from. The module then checks every line against the page text in plain
Python, asks the model once to repair the failures, and drops what still fails:
a line that is not backed by the page never reaches the output.
"""

import json
import logging
import os
from collections.abc import Callable, Sequence
from typing import Any

import dspy

from .errors import ExtractionError
from .schema import (
    ExtractionReport,
    ExtractionStats,
    Ingredient,
    Instruction,
    Recipe,
    RecipeLine,
)
from .text import (
    EXTRACTIVE_THRESHOLD,
    format_block_previews,
    format_selected_blocks,
    is_extractive,
    is_grounded,
    normalize,
    split_blocks,
    strip_markdown,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "openai/gpt-4o-mini"
MODEL_ENV_VAR = "BLOG2RECIPE_MODEL"

StageCallback = Callable[[str], None]

_NO_RECIPE_WARNING = "no recipe found on this page"


class LocateRecipe(dspy.Signature):
    """Find the recipe on a blog page and name the blocks it lives in.

    The page mixes the author's story, navigation, ads, nutrition notes and reader
    comments. Reader comments often mention other quantities or substitutions: they
    are not the recipe. Select only the blocks written by the author that contain the
    ingredient list or the step-by-step instructions; a block may hold a heading plus
    its list. When the page holds no recipe written by the author, say so.
    """

    blocks: str = dspy.InputField(
        desc="Numbered text blocks of the page, in page order, one per line as '[b<id>] preview text'."
    )
    title_hint: str | None = dspy.InputField(default=None, desc="The page title, if known; it often names the recipe.")
    has_recipe: bool = dspy.OutputField(desc="True only if the author's recipe (ingredients or instructions) is on this page.")
    recipe_block_ids: list[int] = dspy.OutputField(
        desc="Ids (the number after 'b') of the blocks that belong to the recipe, in page order. Empty when has_recipe is False."
    )
    title: str | None = dspy.OutputField(default=None, desc="The recipe name as the author wrote it, or null.")


class ExtractRecipe(dspy.Signature):
    """Extract the ingredients and instructions from the recipe blocks of a blog page.

    Rules for every line:
    - `text` is the recipe line: copy the author's sentence and remove the useless
      parts only (anecdotes, asides, addresses to the reader, parentheticals, personal
      notes). Never paraphrase, never add words that are not in the sentence, never
      merge quantities from different sentences.
    - `evidence` is the exact sentence or list item, copied character for character
      from the blocks, that `text` was cut from. It must appear verbatim in the blocks.
    - One line per ingredient and per step, in the author's order. Ignore reader
      comments entirely, even when they appear in the blocks.
    - For ingredients, fill `quantity`, `unit` and `name` from `text` when they are
      explicit; leave them null otherwise.
    """

    blocks: str = dspy.InputField(desc="The selected recipe blocks, formatted as '[b<id>] text'.")
    title_hint: str | None = dspy.InputField(default=None, desc="The recipe name found on the page, if any.")
    title: str | None = dspy.OutputField(default=None, desc="The recipe name, or null.")
    servings: str | None = dspy.OutputField(
        default=None, desc="Servings or portions as written, e.g. 'serves 4' or '6 parts', or null."
    )
    ingredients: list[Ingredient] = dspy.OutputField(desc="The ingredient lines.")
    steps: list[RecipeLine] = dspy.OutputField(desc="The step lines, in order.")


class RegroundItems(dspy.Signature):
    """Repair recipe lines whose quote was not found word for word in the blocks.

    Return exactly one item per input item, in the same order. Set `evidence` to the
    sentence or list item copied character for character from `blocks` that the line
    comes from, and `text` to that sentence with only the useless parts removed.
    """

    blocks: str = dspy.InputField(desc="The recipe blocks, formatted as '[b<id>] text'.")
    rejected_items: str = dspy.InputField(desc="JSON list of the rejected items, each with 'kind', 'text' and 'evidence'.")
    items_out: list[RecipeLine] = dspy.OutputField(desc="One repaired item per input item, same order.")


def configure_lm(
    model: str | None = None,
    *,
    api_key: str | None = None,
    api_base: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    cache: bool = True,
) -> dspy.LM:
    """Build the language model; ``model`` falls back to ``BLOG2RECIPE_MODEL``, then the default."""

    chosen = model or os.environ.get(MODEL_ENV_VAR) or DEFAULT_MODEL
    options: dict[str, Any] = {}
    if api_key:
        options["api_key"] = api_key
    if api_base:
        options["api_base"] = api_base
    if temperature is not None:
        options["temperature"] = temperature
    if max_tokens is not None:
        options["max_tokens"] = max_tokens
    try:
        return dspy.LM(chosen, cache=cache, **options)
    except (dspy.LMError, ValueError) as error:
        raise ExtractionError(
            f"could not configure the language model {chosen!r}: {error}",
            hint="check --model (provider/model), --temperature and --max-tokens; "
            "OpenAI reasoning models refuse a temperature other than 1.0 and max_tokens below 16000",
        ) from error


class RecipeExtractor(dspy.Module):
    """Locate the recipe, extract its lines, keep only the lines backed by the page."""

    extractive_threshold: float

    def __init__(self, *, extractive_threshold: float = EXTRACTIVE_THRESHOLD) -> None:
        super().__init__()
        self.locate = dspy.ChainOfThought(LocateRecipe)
        self.extract = dspy.ChainOfThought(ExtractRecipe)
        self.reground = dspy.Predict(RegroundItems)
        self.extractive_threshold = extractive_threshold

    def forward(
        self,
        page_text: str,
        *,
        url: str = "",
        title_hint: str | None = None,
        on_stage: StageCallback | None = None,
    ) -> ExtractionReport:
        blocks = split_blocks(page_text)
        stats = ExtractionStats(page_chars=len(page_text), blocks=len(blocks))
        if not blocks:
            return ExtractionReport(url=url, recipe=None, warnings=["the page has no readable text"], stats=stats)

        _stage(on_stage, "Locating the recipe")
        located = _call(self.locate, blocks=format_block_previews(blocks), title_hint=title_hint)
        ids = sorted({index for index in _as_ints(located.recipe_block_ids) if 0 <= index < len(blocks)})
        stats.recipe_block_ids = ids
        if not located.has_recipe or not ids:
            return ExtractionReport(url=url, recipe=None, warnings=[_NO_RECIPE_WARNING], stats=stats)

        source = format_selected_blocks(blocks, ids)
        _stage(on_stage, "Extracting ingredients and instructions")
        extracted = _call(self.extract, blocks=source, title_hint=located.title)
        candidates: dict[str, list[RecipeLine]] = {
            "ingredient": list(extracted.ingredients),
            "instruction": list(extracted.steps),
        }
        stats.raw_items = sum(len(items) for items in candidates.values())

        _stage(on_stage, f"Checking {stats.raw_items} lines against the page")
        backed = {kind: [self._is_backed(item, source) for item in items] for kind, items in candidates.items()}
        failures = [
            (kind, position)
            for kind, items in candidates.items()
            for position in range(len(items))
            if not backed[kind][position]
        ]

        fixes: dict[tuple[str, int], RecipeLine] = {}
        if failures:
            _stage(on_stage, f"Repairing {len(failures)} line(s)")
            for key, fix in zip(failures, self._reground(source, candidates, failures), strict=False):
                if self._is_backed(fix, source):
                    fixes[key] = fix

        kept: dict[str, list[RecipeLine]] = {"ingredient": [], "instruction": []}
        dropped: list[tuple[str, RecipeLine]] = []
        for kind, items in candidates.items():
            for position, item in enumerate(items):
                fix = fixes.get((kind, position))
                if fix is not None:
                    kept[kind].append(_merge(item, fix))
                elif backed[kind][position]:
                    kept[kind].append(item)
                else:
                    dropped.append((kind, item))

        ingredient_lines = [_cleaned(item) for item in _deduplicated(kept["ingredient"])]
        instruction_lines = [_cleaned(item) for item in _deduplicated(kept["instruction"])]
        ingredients = [Ingredient.model_validate(item.model_dump()) for item in ingredient_lines]
        instructions = [
            Instruction(step=step, text=item.text, evidence=item.evidence)
            for step, item in enumerate(instruction_lines, start=1)
        ]

        stats.repaired_items = len(fixes)
        stats.dropped_items = len(dropped)
        stats.kept_items = len(ingredients) + len(instructions)
        warnings = [
            f"{kind} dropped (not backed by the page after repair): '{item.text.strip()}'"
            for kind, item in dropped
        ]
        if not ingredients and not instructions:
            warnings.insert(0, "no recipe line could be backed by the page text")
            return ExtractionReport(url=url, recipe=None, warnings=warnings, stats=stats)

        recipe = Recipe(
            title=extracted.title or located.title,
            url=url,
            servings=extracted.servings,
            ingredients=ingredients,
            instructions=instructions,
        )
        return ExtractionReport(url=url, recipe=recipe, warnings=warnings, stats=stats)

    def _is_backed(self, item: RecipeLine, source: str) -> bool:
        return bool(normalize(item.text)) and is_grounded(item.evidence, source) and is_extractive(
            item.text, item.evidence, threshold=self.extractive_threshold
        )

    def _reground(
        self,
        source: str,
        candidates: dict[str, list[RecipeLine]],
        failures: Sequence[tuple[str, int]],
    ) -> list[RecipeLine]:
        payload = json.dumps(
            [
                {"kind": kind, "text": candidates[kind][position].text, "evidence": candidates[kind][position].evidence}
                for kind, position in failures
            ],
            ensure_ascii=False,
        )
        try:
            result = _call(self.reground, blocks=source, rejected_items=payload)
        except ExtractionError as error:
            logger.warning("repair call failed, the rejected lines stay rejected: %s", error)
            return []
        return list(result.items_out)


def _stage(on_stage: StageCallback | None, message: str) -> None:
    if on_stage is not None:
        on_stage(message)


def _call(predictor: dspy.Module, **kwargs: Any) -> Any:
    """Run a predictor and translate DSPy's errors into :class:`ExtractionError`."""

    try:
        return predictor(**kwargs)
    except dspy.AdapterParseError as error:
        raise ExtractionError(
            f"the model answered in a form that could not be read as {type(predictor).__name__}: {error.message}"
        ) from error
    except dspy.LMAuthError as error:
        raise ExtractionError(
            f"the model provider rejected the credentials: {error}",
            hint="check the provider API key environment variable (for example OPENAI_API_KEY or ANTHROPIC_API_KEY)",
        ) from error
    except dspy.LMConfigurationError as error:
        raise ExtractionError(
            f"the language model is not configured correctly: {error}",
            hint="check --model (provider/model), --api-base, the provider API key, --temperature and --max-tokens",
        ) from error
    except dspy.LMError as error:
        raise ExtractionError(f"the language model call failed: {error}") from error
    except ValueError as error:
        if "No LM is loaded" in str(error):
            raise ExtractionError(
                "no language model configured",
                hint="pass --model, set BLOG2RECIPE_MODEL, or fill the [llm] section of the configuration file",
            ) from error
        raise


def _as_ints(values: Any) -> list[int]:
    if values is None:
        return []
    if isinstance(values, (int, str)):
        values = [values]
    result = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _merge(original: RecipeLine, fix: RecipeLine) -> RecipeLine:
    update: dict[str, Any] = {"text": fix.text, "evidence": fix.evidence}
    if fix.text != original.text and isinstance(original, Ingredient):
        update.update(quantity=None, unit=None, name=None)
    return original.model_copy(update=update)


def _cleaned[LineT: RecipeLine](item: LineT) -> LineT:
    return item.model_copy(update={"text": strip_markdown(item.text), "evidence": strip_markdown(item.evidence)})


def _deduplicated[LineT: RecipeLine](items: Sequence[LineT]) -> list[LineT]:
    seen: set[str] = set()
    unique: list[LineT] = []
    for item in items:
        key = normalize(item.text)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique
