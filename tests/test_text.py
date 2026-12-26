from blog2recipe.text import (
    Block,
    contains_truncation,
    content_tokens,
    extractive_ratio,
    format_block_previews,
    format_selected_blocks,
    is_extractive,
    is_grounded,
    normalize,
    split_blocks,
    strip_markdown,
)

PAGE = """# Grandma's chocolate cake

Every Sunday, my grandmother would bake this cake. The whole street could smell it,
I swear, and we would wait on the kitchen steps for hours.

## Ingredients

- 200g dark chocolate (the good stuff, 70%)
- 100g **butter**, softened [buy it here](https://shop.example/butter)
- 3 eggs

## Instructions

1. Preheat your oven to 180°C (I usually do this while the kids get ready).
2. Melt the chocolate with the butter in a bain-marie – slowly, slowly.

> Try it with crème fraîche.

---

![cake](https://example.com/cake.jpg)

## Notes
"""


def test_normalize_strips_markdown_markers():
    assert normalize("- 100g **butter**, softened [buy it here](https://shop.example/butter)") == (
        "100g butter, softened buy it here"
    )


def test_normalize_maps_typographic_characters():
    assert normalize("\u201cGrandma\u2019s\u201d cake \u2013 200\u00a0g") == '"grandma\'s" cake - 200 g'


def test_normalize_strips_bullets_headings_and_numbers_per_line():
    assert normalize("## Ingredients\n- 200g chocolate\n1. Preheat oven") == "ingredients 200g chocolate preheat oven"


def test_normalize_keeps_decimal_numbers():
    assert normalize("2.5 kg flour") == "2.5 kg flour"


def test_normalize_strips_block_markers_and_casefolds():
    assert normalize("[b3] CAFÉ") == "café"


def test_normalize_is_empty_for_markup_only_text():
    assert normalize("![cake](https://example.com/cake.jpg)") == ""
    assert normalize("<div> </div>") == ""


def test_split_blocks_merges_headings_and_drops_noise():
    blocks = split_blocks(PAGE.replace("\n", "\r\n"))

    texts = [block.text for block in blocks]
    assert [block.id for block in blocks] == list(range(len(blocks)))
    assert texts[0].startswith("# Grandma's chocolate cake\n")
    assert texts[1].startswith("## Ingredients\n- 200g dark chocolate")
    assert texts[2].startswith("## Instructions\n1. Preheat")
    assert texts[3] == "> Try it with crème fraîche."
    assert texts[-1] == "## Notes"
    assert all("cake.jpg" not in text for text in texts)
    assert all(text.strip("-\n ") for text in texts)


def test_format_block_previews_truncates_long_blocks():
    blocks = [Block(0, "short"), Block(1, "word " * 100)]
    previews = format_block_previews(blocks, max_per_block=20)

    lines = previews.splitlines()
    assert lines[0] == "[b0] short"
    assert lines[1].startswith("[b1] word word word")
    assert lines[1].endswith("...")
    assert len(lines[1]) < 40


def test_format_block_previews_keeps_every_block_on_huge_pages():
    blocks = [Block(index, "x" * 500) for index in range(1000)]
    previews = format_block_previews(blocks, max_total=10_000)

    assert len(previews.splitlines()) == 1000
    assert len(previews) < 1000 * 30


def test_format_selected_blocks_keeps_page_order_and_ignores_unknown_ids():
    blocks = split_blocks(PAGE)
    selected = format_selected_blocks(blocks, [2, 0, 99])

    assert selected.startswith("[b0] # Grandma's")
    assert "\n\n[b2] ## Instructions" in selected
    assert "b99" not in selected


def test_content_tokens_drops_single_letters_and_punctuation():
    assert content_tokens("200 g dark chocolate (70%)") == ["200", "dark", "chocolate", "70"]


def test_content_tokens_splits_digits_from_letters():
    assert content_tokens("200g dark chocolate, 3 eggs") == ["200", "dark", "chocolate", "3", "eggs"]
    assert is_extractive("200 g dark chocolate", "200g dark chocolate (the good stuff, 70%)")


def test_extractive_ratio_rewards_trimmed_sentences_and_penalizes_additions():
    evidence = "So first, preheat your oven to 180°C (I usually do this while the kids are getting ready)."

    assert extractive_ratio("Preheat your oven to 180°C.", evidence) == 1.0
    assert is_extractive("Preheat your oven to 180°C.", evidence)
    assert not is_extractive("Preheat the oven to 200°C and grease the tin thoroughly.", evidence)
    assert extractive_ratio("", evidence) == 0.0


def test_is_grounded_tolerates_formatting_but_not_wording():
    source = "## Steps\n\n1. Preheat your oven to 180°C \u2013 I usually do this early.\n- 100g butter\n- 3 eggs"

    assert is_grounded("Preheat your oven to 180°C – I usually do this early.", source)
    assert is_grounded("100g butter 3 eggs", source)
    assert not is_grounded("Preheat your oven to 180°C.", source)
    assert not is_grounded("", source)


def test_contains_truncation_detects_lightpanda_marker():
    assert contains_truncation("some text\n[truncated]\n")
    assert not contains_truncation("some [truncated] text")


def test_strip_markdown_keeps_words_and_drops_syntax():
    assert strip_markdown("- 100g **butter**, [softened](https://x.y) \n") == "100g butter, softened"
    assert strip_markdown("## Ingredients\n1. Preheat the oven") == "Ingredients Preheat the oven"
    assert strip_markdown("") == ""
