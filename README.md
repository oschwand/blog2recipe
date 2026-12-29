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
- `blog2recipe serve` puts the same pipeline behind a minimal web interface and a
  JSON API, in one process, with no build step.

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
`~/.dspy_cache` by default), `XDG_CONFIG_HOME`, and for `serve` only:
`BLOG2RECIPE_HOST`, `BLOG2RECIPE_PORT`, `BLOG2RECIPE_TIMEOUT_S`.

## Exit codes

| Code | Meaning                                                    |
| ---- | ---------------------------------------------------------- |
| 0    | Success                                                    |
| 1    | Unexpected error (also a busy port for `serve`)            |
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

## Web interface

```bash
uv run blog2recipe serve                      # http://127.0.0.1:8000
uv run blog2recipe serve --host 0.0.0.0 --port 8080 -v
```

One process serves a single page (paste the address of a recipe, read the
recipe, show the sentence each line was cut from) and a JSON API. Extractions
run one at a time on a single worker thread, so two pages are never fetched or
read by the model concurrently; `--timeout-s` (300 by default) bounds how long a
request waits for its turn and its extraction.

| Route              | Body                                             | Response                                                              |
| ------------------ | ------------------------------------------------ | --------------------------------------------------------------------- |
| `POST /api/extract` | `{"url": "https://blog.example/chocolate-cake"}` | `200`: the same object as `--format json` (`recipe` is `null`, with `warnings`, when no line survived the checks) |
| `GET /api/health`  |                                                  | `{"status": "ok", "version": "…"}`                                 |
| `GET /docs`        |                                                  | The OpenAPI documentation generated by FastAPI                        |

Errors always come as `{"error": {"code", "message", "hint", ...}}`:

| Status | `code`      | Meaning                                                                  |
| ------ | ----------- | ------------------------------------------------------------------------ |
| `400` | `validation` | Missing or malformed `url` (http and https only)                          |
| `422` | `fetch`     | The page could not be fetched; `http_status` is the page's own status     |
| `429` | `busy`      | Two requests already wait for the worker; retry after `Retry-After`       |
| `500` | `model`     | Language model configuration or call failure, with `hint`                 |
| `504` | `timeout`   | `--timeout-s` elapsed; the extraction keeps running on the server         |

```bash
curl -s localhost:8000/api/extract -H 'Content-Type: application/json' \
     -d '{"url": "https://blog.example/chocolate-cake"}' | jq .recipe.title
```

The API fetches any http(s) address a client sends: keep the default
`127.0.0.1` binding, or put it behind an authenticated reverse proxy.

## Deployment

On a machine with the repository and [uv](https://docs.astral.sh/uv/):

```bash
git pull && uv sync
uv run blog2recipe serve --host 127.0.0.1 --port 8000
```

A systemd unit:

```ini
[Unit]
Description = blog2recipe web interface
After = network-online.target

[Service]
WorkingDirectory = /srv/blog2recipe
EnvironmentFile = /srv/blog2recipe/.env
ExecStart = /home/olivier/.local/bin/uv run blog2recipe serve
Restart = on-failure

[Install]
WantedBy = multi-user.target
```

`.env` holds the provider key (`OPENAI_API_KEY`, ...), `BLOG2RECIPE_MODEL` and
the `serve` settings (`BLOG2RECIPE_HOST`, `BLOG2RECIPE_PORT`,
`BLOG2RECIPE_TIMEOUT_S`). A request takes 30 s to a minute, so a reverse proxy
in front must allow long reads (nginx: `proxy_read_timeout 300s;`).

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
