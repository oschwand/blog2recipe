# blog2recipe

Turn a recipe blog post (the story, the ads and the whole comment thread) into a
structured recipe: a list of ingredients and a list of instructions.

Every line of the output is cut from a sentence of the page. The sentence travels
with the line as its `evidence`, and the tool checks in plain Python that the
quote really appears in the page and that the line is essentially a selection of
its words. A line that fails the check gets one repair attempt from the model,
then is dropped with a warning: nothing invented reaches the output.

- The page is downloaded and rendered as markdown with
  [Lightpanda](https://lightpanda.io) (headless browser bundled in the wheel).
- The recipe is located and extracted with [DSPy](https://dspy.ai), in two model
  calls: one that looks at cheap previews of every block of the page and names
  the ones that hold the recipe (which is how reader comments stay out), and one
  that reads only those blocks and returns the lines with their quotes.

## Install

```bash
uv sync
```

## Quick start

```bash
# Rich tables on the terminal
uv run blog2recipe https://blog.example/chocolate-cake

# A markdown file
uv run blog2recipe https://blog.example/chocolate-cake --format markdown > cake.md

# Machine readable, one object per line for several pages
uv run blog2recipe extract --format jsonl https://blog.example/a https://blog.example/b > recipes.jsonl

# No evidence column
uv run blog2recipe https://blog.example/chocolate-cake --no-evidence

# Work on a page saved earlier (for instance from --debug-dir), without fetching
uv run blog2recipe --input debug/page.md

# See what the page, the blocks and the prompts looked like
uv run blog2recipe https://blog.example/chocolate-cake --debug-dir debug -v
```

The model is any `provider/model` string DSPy understands; the provider's API key
comes from its usual environment variable.

```bash
export OPENAI_API_KEY=...
uv run blog2recipe https://blog.example/chocolate-cake --model openai/gpt-4o-mini

export ANTHROPIC_API_KEY=...
uv run blog2recipe https://blog.example/chocolate-cake --model anthropic/claude-sonnet-4-6

# An OpenAI-compatible local server
uv run blog2recipe https://blog.example/chocolate-cake --model openai/local-model --api-base http://localhost:11434/v1
```

## Output

`--format json` prints one object per page (an array for several pages):

```json
{
  "url": "https://blog.example/chocolate-cake",
  "recipe": {
    "title": "Grandma's chocolate cake",
    "servings": "8",
    "ingredients": [
      {
        "text": "200 g dark chocolate (70%)",
        "quantity": "200",
        "unit": "g",
        "name": "dark chocolate",
        "evidence": "200g dark chocolate (the good stuff, 70%)"
      }
    ],
    "instructions": [
      {
        "step": 1,
        "text": "Preheat your oven to 180°C.",
        "evidence": "Preheat your oven to 180°C (I usually do this while the kids are getting ready)."
      }
    ]
  },
  "warnings": [],
  "stats": {
    "page_chars": 48213,
    "blocks": 97,
    "recipe_block_ids": [12, 13],
    "raw_items": 19,
    "repaired_items": 1,
    "dropped_items": 1,
    "kept_items": 18,
    "strip_level": "clutter"
  }
}
```

`recipe` is `null` when no recipe was found or when no line survived the checks;
`warnings` then says why. `stats` tells how much of the page and of the model
output was kept.

## Configuration

Settings live in `$XDG_CONFIG_HOME/blog2recipe/config.toml`
(`~/.config/blog2recipe/config.toml` by default). The file is optional;
`blog2recipe config init` writes a commented template and `blog2recipe config show`
prints the location and the settings.

```toml
[llm]
model = "openai/gpt-4o-mini"
# api_base = "http://localhost:11434/v1"
# Leave temperature and max_tokens unset for OpenAI reasoning models.
cache = true

[fetch]
timeout_ms = 15000
max_bytes = 300000
obey_robots = false

[output]
format = "pretty"     # pretty | markdown | json | jsonl
no_evidence = false
```

Each setting can also come from the command line or from the environment, with
this precedence: **command line > `BLOG2RECIPE_<OPTION>` > configuration file >
default**. For instance `--model`, `BLOG2RECIPE_MODEL`, `llm.model`.

Other environment variables: the provider API keys (`OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`, ...), `DSPY_CACHEDIR` (where DSPy caches model responses,
`~/.dspy_cache` by default), `XDG_CONFIG_HOME`.

## Exit codes

| Code | Meaning                                                    |
| ---- | ---------------------------------------------------------- |
| 0    | Success                                                    |
| 1    | Unexpected error                                           |
| 2    | Usage error                                                |
| 3    | A page could not be fetched (HTTP error, blocked, timeout) |
| 4    | No recipe found, or no line backed by the page             |
| 5    | Language model configuration or call failure               |
| 6    | Configuration file error                                   |

## Python API

```python
import dspy
from blog2recipe import extract_recipe

report = extract_recipe(
    "https://blog.example/chocolate-cake",
    lm=dspy.LM("openai/gpt-4o-mini"),
)
for ingredient in report.recipe.ingredients:
    print(ingredient.text, "<-", ingredient.evidence)
```

## Development

```bash
uv run pytest          # the whole suite; no network needed
uvx basedpyright --level error --pythonpath .venv/bin/python src tests
```

Tests serve `tests/fixtures/*.html` from a local HTTP server for Lightpanda and
replay canned model answers through `tests/fakes.py` (a scripted `dspy.BaseLM`).

## Limitations

- One recipe per page: when a page holds several, the dominant one is extracted.
- Recipes embedded as images or widgets cannot be extracted; the tool reports no
  recipe rather than guessing.
- The grounding checks are tolerant to formatting, not to language: a line whose
  words are not in its quote is rejected, whatever the page's language.

## License

The client library is Apache-2.0. The bundled Lightpanda browser binary is
licensed separately under AGPL-3.0; see
[lightpanda-io/browser](https://github.com/lightpanda-io/browser).
