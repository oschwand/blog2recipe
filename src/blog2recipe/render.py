"""Render an :class:`ExtractionReport`: rich for the terminal, plain text for pipes and files."""

from __future__ import annotations

import json
from collections.abc import Sequence

from rich import box
from rich.console import Console
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from .schema import ExtractionReport, Recipe, RecipeLine

OUTPUT_FORMATS: tuple[str, ...] = ("pretty", "markdown", "json", "jsonl")


def to_json(reports: Sequence[ExtractionReport]) -> str:
    """One JSON object for a single report, a JSON array for several."""

    if len(reports) == 1:
        return json.dumps(reports[0].model_dump(mode="json"), ensure_ascii=False, indent=2)
    return json.dumps([report.model_dump(mode="json") for report in reports], ensure_ascii=False, indent=2)


def to_jsonl(reports: Sequence[ExtractionReport]) -> str:
    """One JSON object per line."""

    return "\n".join(json.dumps(report.model_dump(mode="json"), ensure_ascii=False) for report in reports)


def to_markdown(report: ExtractionReport, *, include_evidence: bool = True) -> str:
    """The recipe as a markdown document, with the backing sentences and the warnings."""

    recipe = report.recipe
    lines: list[str] = [f"# {_title(recipe)}", "", f"Source: {report.url}"]
    if recipe is not None and recipe.servings:
        lines.append(f"Servings: {recipe.servings}")

    if recipe is None:
        lines += ["", "_No recipe could be extracted from this page._"]
    else:
        lines += ["", "## Ingredients", ""]
        lines += [f"- {ingredient.text}" for ingredient in recipe.ingredients] or ["_None found._"]
        lines += ["", "## Instructions", ""]
        lines += [f"{instruction.step}. {instruction.text}" for instruction in recipe.instructions] or ["_None found._"]
        if include_evidence:
            lines += ["", "## Sources", "", "Verbatim sentence each line was cut from:", ""]
            lines += [f'- Ingredient: "{ingredient.evidence}"' for ingredient in recipe.ingredients]
            lines += [f'- Step {instruction.step}: "{instruction.evidence}"' for instruction in recipe.instructions]

    if report.warnings:
        lines += ["", "## Warnings", ""]
        lines += [f"- {warning}" for warning in report.warnings]
    return "\n".join(lines) + "\n"


def print_pretty(report: ExtractionReport, console: Console, *, include_evidence: bool = True) -> None:
    """Render the report with rules and tables; model text goes in ``Text`` objects so that
    brackets in quotes are never taken for rich markup."""

    recipe = report.recipe
    console.print(Rule(Text(_title(recipe), style="bold"), align="left"))
    console.print(Text(f"Source: {report.url}", style="dim"))
    if recipe is not None and recipe.servings:
        console.print(Text(f"Servings: {recipe.servings}", style="dim"))

    if recipe is None:
        console.print(Text("No recipe could be extracted from this page.", style="yellow"))
    else:
        _print_lines(console, "Ingredients", recipe.ingredients, include_evidence=include_evidence)
        _print_lines(console, "Instructions", recipe.instructions, include_evidence=include_evidence)

    if report.warnings:
        console.print(Rule(Text("Warnings", style="bold yellow"), align="left"))
        for warning in report.warnings:
            console.print(Text(f"- {warning}", style="yellow"))

    stats = report.stats
    summary = Text(f"{stats.blocks} blocks read", style="dim")
    if stats.recipe_block_ids:
        summary.append(f" · recipe in {len(stats.recipe_block_ids)}", style="dim")
    summary.append(f" · {stats.kept_items} lines kept", style="dim")
    if stats.repaired_items:
        summary.append(f" · {stats.repaired_items} repaired", style="dim")
    if stats.dropped_items:
        summary.append(f" · {stats.dropped_items} dropped", style="dim")
    console.print(summary)


def _title(recipe: Recipe | None) -> str:
    if recipe is not None and recipe.title:
        return recipe.title
    return "Recipe"


def _print_lines(console: Console, heading: str, lines: Sequence[RecipeLine], *, include_evidence: bool) -> None:
    console.print(Rule(Text(heading, style="bold cyan"), align="left"))
    if not lines:
        console.print(Text("None found.", style="dim"))
        return
    table = Table(box=box.SIMPLE, expand=True, show_edge=False, pad_edge=False)
    table.add_column("#", justify="right", style="dim", width=4)
    table.add_column("Line", ratio=2)
    if include_evidence:
        table.add_column("Evidence", ratio=3)
    for index, line in enumerate(lines, start=1):
        number = getattr(line, "step", None) or index
        row: list[Text] = [Text(str(number), style="dim"), Text(line.text)]
        if include_evidence:
            row.append(Text(line.evidence, style="italic dim"))
        table.add_row(*row)
    console.print(table)
