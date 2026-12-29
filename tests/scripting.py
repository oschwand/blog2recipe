"""A sample blog page and the canned model answers the tests replay on it.

The answers are rendered with DSPy's active adapter, so they stay valid
whichever adapter is configured (DSPy 3.5 defaults to XMLAdapter).
"""

from dspy.adapters.types.reasoning import Reasoning

from blog2recipe.extract import ExtractRecipe, LocateRecipe, RegroundItems
from blog2recipe.schema import ExtractionReport, ExtractionStats, Ingredient, Instruction, Recipe
from blog2recipe.text import split_blocks
from tests.fakes import completion

PAGE = """# Grandma's chocolate cake

Every Sunday, my grandmother would bake this cake. The whole street could smell it, I swear.

## Ingredients
- 200g dark chocolate (the good stuff, 70%)
- 100g **butter**, softened

## Instructions
1. Preheat your oven to 180°C (I usually do this while the kids are getting ready).
2. Melt the chocolate with the butter in a bain-marie.

## 42 comments
Julie

Made this yesterday! I substituted the butter with 80g of coconut oil.
"""

CHOCOLATE = {
    "text": "200 g dark chocolate",
    "quantity": "200",
    "unit": "g",
    "name": "dark chocolate",
    "evidence": "200g dark chocolate (the good stuff, 70%)",
}
BUTTER = {"text": "100 g butter, softened", "evidence": "100g **butter**, softened"}
COCONUT = {"text": "80 g coconut oil", "evidence": "substituted the butter with 80g of coconut oil"}
PREHEAT = {
    "text": "Preheat your oven to 180°C.",
    "evidence": "Preheat your oven to 180°C (I usually do this while the kids are getting ready).",
}
MELT = {
    "text": "Melt the chocolate with the butter in a bain-marie.",
    "evidence": "Melt the chocolate with the butter in a bain-marie.",
}
INVENTED = {
    "text": "Whisk the eggs with sugar until pale and fluffy.",
    "evidence": "Melt the chocolate with the butter in a bain-marie.",
}


def block_id(page: str, needle: str) -> int:
    return next(block.id for block in split_blocks(page) if needle in block.text)


def located(page: str = PAGE, *needles: str, has_recipe: bool = True) -> str:
    ids = [block_id(page, needle) for needle in needles]
    return completion(
        LocateRecipe,
        plan=("Look for the lists.", Reasoning),
        has_recipe=has_recipe,
        recipe_block_ids=ids,
        title="Grandma's chocolate cake",
    )


def extracted(**overrides: object) -> str:
    fields: dict[str, object] = {
        "plan": ("Copy each line.", Reasoning),
        "title": "Grandma's chocolate cake",
        "servings": "8",
        "ingredients": [CHOCOLATE, BUTTER],
        "steps": [PREHEAT, MELT],
    }
    fields.update(overrides)
    return completion(ExtractRecipe, **fields)


def repaired(*items: dict[str, str]) -> str:
    return completion(RegroundItems, items_out=list(items))


def happy_path(page: str = PAGE) -> list[str]:
    return [located(page, "Ingredients", "Instructions"), extracted()]


def canned_report(url: str = "https://blog.example/cake") -> ExtractionReport:
    """A well-formed report with one ingredient and one step, for tests that do not run the model."""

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
