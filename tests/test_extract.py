from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from blog2recipe.errors import ExtractionError
from blog2recipe.extract import RecipeExtractor, configure_lm
from blog2recipe.pipeline import extract_recipe
from tests.fakes import ScriptedLM
from tests.scripting import (
    BUTTER,
    CHOCOLATE,
    COCONUT,
    INVENTED,
    MELT,
    PAGE,
    PREHEAT,
    block_id,
    extracted,
    happy_path,
    located,
    repaired,
)


def test_extract_keeps_only_lines_backed_by_the_page(configure_lm: Callable[..., ScriptedLM]):
    lm = configure_lm(*happy_path())

    report = RecipeExtractor()(PAGE, url="https://blog.example/cake")

    assert report.recipe is not None
    assert report.recipe.title == "Grandma's chocolate cake"
    assert report.recipe.url == "https://blog.example/cake"
    assert report.recipe.servings == "8"
    assert [ingredient.text for ingredient in report.recipe.ingredients] == ["200 g dark chocolate", "100 g butter, softened"]
    assert report.recipe.ingredients[0].quantity == "200"
    assert report.recipe.ingredients[1].evidence == "100g butter, softened"
    assert [instruction.step for instruction in report.recipe.instructions] == [1, 2]
    assert report.recipe.instructions[1].text == "Melt the chocolate with the butter in a bain-marie."
    assert report.warnings == []
    assert report.stats.recipe_block_ids == [block_id(PAGE, "Ingredients"), block_id(PAGE, "Instructions")]
    assert report.stats.raw_items == 4
    assert report.stats.repaired_items == 0
    assert report.stats.dropped_items == 0
    assert report.stats.kept_items == 4
    assert len(lm.engine_impl.requests) == 2


def test_locate_sees_the_comments_but_extract_does_not(configure_lm: Callable[..., ScriptedLM]):
    lm = configure_lm(*happy_path())

    RecipeExtractor()(PAGE)

    locate_prompt, extract_prompt = (prompt for _, prompt in lm.engine_impl.prompts)
    assert "[b0] # Grandma's chocolate cake" in locate_prompt
    assert "coconut oil" in locate_prompt
    assert "coconut oil" not in extract_prompt
    assert "[b1] ## Ingredients" in extract_prompt


def test_extract_reports_no_recipe_and_stops_after_locating(configure_lm: Callable[..., ScriptedLM]):
    lm = configure_lm(located(has_recipe=False))

    report = RecipeExtractor()(PAGE, url="https://blog.example/no-recipe")

    assert report.recipe is None
    assert report.warnings == ["no recipe found on this page"]
    assert len(lm.engine_impl.requests) == 1


def test_extract_repairs_a_line_quoted_from_the_wrong_place(configure_lm: Callable[..., ScriptedLM]):
    lm = configure_lm(located(PAGE, "Ingredients", "Instructions"), extracted(ingredients=[CHOCOLATE, COCONUT]), repaired(BUTTER))

    report = RecipeExtractor()(PAGE)

    assert report.recipe is not None
    assert [ingredient.text for ingredient in report.recipe.ingredients] == ["200 g dark chocolate", "100 g butter, softened"]
    assert report.recipe.ingredients[1].quantity is None
    assert report.stats.repaired_items == 1
    assert report.stats.dropped_items == 0
    assert report.warnings == []
    assert len(lm.engine_impl.requests) == 3
    assert "coconut oil" in lm.engine_impl.prompts[2][1]


def test_extract_drops_a_line_that_stays_ungrounded_and_renumbers_steps(configure_lm: Callable[..., ScriptedLM]):
    configure_lm(
        located(PAGE, "Ingredients", "Instructions"),
        extracted(steps=[PREHEAT, {"text": "Bake for 40 minutes", "evidence": "Bake for 40 minutes"}]),
        repaired({"text": "Bake for 40 minutes", "evidence": "Bake for 40 minutes at 180°C"}),
    )

    report = RecipeExtractor()(PAGE)

    assert report.recipe is not None
    assert [instruction.step for instruction in report.recipe.instructions] == [1]
    assert report.recipe.instructions[0].text == "Preheat your oven to 180°C."
    assert report.stats.dropped_items == 1
    assert report.warnings == ["instruction dropped (not backed by the page after repair): 'Bake for 40 minutes'"]


def test_extract_rejects_text_that_invents_words(configure_lm: Callable[..., ScriptedLM]):
    configure_lm(located(PAGE, "Ingredients", "Instructions"), extracted(steps=[PREHEAT, INVENTED]), repaired(MELT))

    report = RecipeExtractor()(PAGE)

    assert report.recipe is not None
    assert report.recipe.instructions[1].text == "Melt the chocolate with the butter in a bain-marie."
    assert report.stats.repaired_items == 1


def test_extract_deduplicates_identical_lines(configure_lm: Callable[..., ScriptedLM]):
    configure_lm(located(PAGE, "Ingredients", "Instructions"), extracted(ingredients=[CHOCOLATE, CHOCOLATE, BUTTER]))

    report = RecipeExtractor()(PAGE)

    assert report.recipe is not None
    assert [ingredient.text for ingredient in report.recipe.ingredients] == ["200 g dark chocolate", "100 g butter, softened"]
    assert report.stats.kept_items == 4


def test_extract_returns_no_recipe_when_nothing_survives(configure_lm: Callable[..., ScriptedLM]):
    configure_lm(located(PAGE, "Ingredients", "Instructions"), extracted(ingredients=[COCONUT], steps=[]), repaired(COCONUT))

    report = RecipeExtractor()(PAGE)

    assert report.recipe is None
    assert report.warnings[0] == "no recipe line could be backed by the page text"
    assert report.stats.dropped_items == 1


def test_extract_reports_stages(configure_lm: Callable[..., ScriptedLM]):
    configure_lm(*happy_path())
    stages: list[str] = []

    RecipeExtractor()(PAGE, on_stage=stages.append)

    assert stages == ["Locating the recipe", "Extracting ingredients and instructions", "Checking 4 lines against the page"]


def test_extract_translates_unreadable_model_answers(configure_lm: Callable[..., ScriptedLM]):
    configure_lm("not a structured answer", "still not a structured answer")

    with pytest.raises(ExtractionError, match="could not be read"):
        RecipeExtractor()(PAGE)


def test_extract_handles_a_page_without_text():
    report = RecipeExtractor()("   \n\n ")

    assert report.recipe is None
    assert report.warnings == ["the page has no readable text"]


def test_configure_lm_picks_model_from_argument_env_or_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("BLOG2RECIPE_MODEL", raising=False)

    assert configure_lm(cache=False).model == "openai/gpt-4o-mini"

    monkeypatch.setenv("BLOG2RECIPE_MODEL", "anthropic/claude-sonnet-4-6")
    assert configure_lm(cache=False).model == "anthropic/claude-sonnet-4-6"
    assert configure_lm("openai/gpt-4o-mini", cache=False).model == "openai/gpt-4o-mini"


def test_configure_lm_translates_configuration_errors():
    with pytest.raises(ExtractionError, match="temperature"):
        configure_lm("openai/gpt-5", temperature=0.2, cache=False)


@pytest.fixture
def page_file(tmp_path: Path) -> Path:
    path = tmp_path / "page.md"
    path.write_text(PAGE, encoding="utf-8")
    return path


def test_extract_recipe_runs_from_another_thread(configure_lm: Callable[..., ScriptedLM], page_file: Path):
    lm = configure_lm(*happy_path())

    with ThreadPoolExecutor(max_workers=1) as pool:
        report = pool.submit(extract_recipe, str(page_file), lm=lm, from_file=True).result(timeout=30)

    assert report.recipe is not None
    assert report.recipe.title == "Grandma's chocolate cake"
