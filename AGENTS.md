# AGENTS.md

Guidance for agents working in this repository. Everything below was observed in
the installed dependencies (`lightpanda 1.0.10`, `dspy 3.5.1`, `click 8.5`,
`rich 15`); re-check it after a dependency upgrade.

## What this is

`blog2recipe` turns a recipe blog page into a structured recipe whose every line
is cut from a verbatim sentence of the page. Pipeline, in order:

1. `fetch.py` downloads the page with Lightpanda and renders it as markdown. That
   markdown is the single source of truth for everything after.
2. `text.py` (pure, stdlib-only) splits it into `[b<id>]` blocks and holds the
   grounding rules: `is_grounded` (quote appears in the page after
   `normalize`) and `is_extractive` (≥ 80 % of the line's tokens come from the
   quote; digits and letters are separate tokens so `200g` matches `200 g`).
3. `extract.py` runs two DSPy calls from `RecipeExtractor(dspy.Module)`:
   `locate` (previews of every block → block ids, which keeps reader comments
   out) then `extract` (selected blocks only → lines with `evidence`). It then
   checks every line with `text.py`, repairs failures once with `reground`,
   drops what still fails, dedupes, numbers the steps, and strips markdown
   syntax from the lines that reach the output.
4. `pipeline.py` ties fetch + extract together and fills `--debug-dir`.
5. `render.py` (rich tables / markdown / json) and `cli.py` (click) present it.

## Commands

```bash
uv sync                                   # install, including the dev group
uv run pytest                             # whole suite, no network needed (~2 s)
uv run pytest tests/test_extract.py -q    # one file
uvx basedpyright --level error --pythonpath .venv/bin/python src tests
uv run blog2recipe --help
uv run blog2recipe --input tests/fixtures/recipe_blog.html   # needs a real model key
```

Library import of a predictor needs an LM: tests inject `tests/fakes.ScriptedLM`.

## Layout

- `src/blog2recipe/` is a `src` layout built by `uv_build`; the console script is
  `blog2recipe = blog2recipe:main`, and `main()` imports `blog2recipe.cli` lazily.
- `tests/fixtures/*.html` are served by `tests/conftest.py::http_server`
  (a `ThreadingHTTPServer` on a free port) so Lightpanda runs for real in tests.
- `tests/fakes.py`: `ScriptedLM` (a `dspy.BaseLM` with a scripted engine) and
  `completion()` which renders canned answers with DSPy's active adapter.
- `tests/scripting.py`: the sample page and the canned answers used by the
  extractor and CLI tests.

## Gotchas: Lightpanda

- `Browser()` spawns the bundled binary **in the constructor** (not lazily).
  Always close it; `fetch_page` borrows one when given, owns one otherwise.
- `page.goto()` returns a `PageResult`, a `str` subclass with `.url`,
  `.http_status`, `.title`. A 404 or a blocked page does **not** raise: check
  `http_status >= 400`. Use `wait_until="domcontentloaded"` then a best-effort
  `wait_for_state("networkidle", 5000)`; a timeout there is never fatal.
- `page.markdown(strip=...)`: `{"clutter": True}` is reader mode. On a classic
  blog it keeps the `<article>` and **drops the comments**; `{"shell": True}`
  drops nav/footer but keeps comments; `None` keeps everything. `fetch_page`
  tries them in that order and falls back when the result is under 500 chars
  (`PageDocument.strip_level` records which one won).
- Markdown rendering observed: headings `#`/`##` directly followed by list items
  with no blank line, bullets `- ` and `1. `, `**bold**` kept, links as
  `[text](url)`, trailing spaces at line ends. `max_bytes` truncation appends a
  literal `[truncated]` marker (`text.contains_truncation`).
- `judge()`, `accept_cookies()`, `login()`, `classify()` call a decision model
  inside the browser and need `TYPESAFE_API_KEY` or Gemini keys. Do not use
  them here; a cookie banner overlays the page but leaves the text in the DOM.
- Errors: `ProcessError` (binary), `ProtocolError` (JSON-RPC), `ToolError`
  (tool). `fetch_page` maps all of them to `FetchError`.

## Gotchas: DSPy 3.5

- **The default adapter is `XMLAdapter`**, not `ChatAdapter`. Scripted answers in
  tests must therefore be rendered by the adapter itself: use
  `tests.fakes.completion(Signature, field=value, ...)`, never hand-written
  `[[ ## field ## ]]` text. `(value, Reasoning)` tuples declare the `plan`
  field that `ChainOfThought` asks for when the LM has no native reasoning (the
  adapter renames `reasoning` → `plan` only at call time).
- A signature field named `instructions` is reserved: it shadows
  `Signature.instructions` and pydantic silently drops the `OutputField`, which
  fails later with "must be declared with InputField or OutputField". The
  extraction signature uses `steps`.
- Predictors are keyword-only. `dspy.configure(lm=...)` may only be called from
  the thread that first called it (fine in the CLI and in pytest).
- A parse failure raises `AdapterParseError`, and `ChatAdapter`/`XMLAdapter`
  automatically retry once through `JSONAdapter`, which **consumes another LM
  call**: a scripted LM needs one more canned answer than you would expect.
- Model responses are cached on disk by default (`DSPY_CACHEDIR`,
  `~/.dspy_cache`). `ScriptedLM` passes `cache=False`; `configure_lm` honours
  `--no-cache`.
- `dspy.utils.DummyLM` imports `numpy` at module level and numpy is not a
  dependency: that is why `tests/fakes.py` exists.
- Do not pass `temperature=0` to an OpenAI reasoning model: `dspy.LM` raises
  `LMConfigurationError` unless temperature is 1.0/None and `max_tokens ≥ 16000`.
  The CLI leaves both unset by default.
- `Module.__call__` is typed as returning `Prediction`; our `forward` returns an
  `ExtractionReport`, hence the `cast` in `pipeline.py`.
- `dspy.inspect_history(n, file=...)` writes the prompts; `--debug-dir` uses it
  for `history.txt`.

## Gotchas: click and rich

- Exit codes: click owns 1 (`ClickException`) and 2 (`UsageError`). Ours are 3
  fetch, 4 no recipe, 5 LM, 6 config, declared as `CliError` subclasses because
  `ClickException.exit_code` is a `ClassVar`. A command's return value is ignored
  in standalone mode: raise `click.exceptions.Exit(code)` instead.
- `blog2recipe URL` works because `DefaultCommandGroup` routes an unknown first
  argument to `extract` (`NoSuchCommand`). Options before the URL
  (`blog2recipe --model x URL`) are a usage error; write
  `blog2recipe extract --model x URL`.
- `auto_envvar_prefix` on a group prefixes subcommand options with the command
  name (`BLOG2RECIPE_EXTRACT_MODEL`), so every option declares its `envvar=`
  explicitly through `_opt()`. Configuration merging relies on
  `ctx.get_parameter_source(name) is ParameterSource.DEFAULT` (`config.apply_config`).
- Do not export the click group as `blog2recipe.cli`: it shadows the module of
  the same name and `import blog2recipe.cli as m` then yields the group.
- Model text contains `[...]` (quotes, markdown): always wrap it in `rich.text.Text`
  before printing, otherwise rich reads it as markup. Progress, warnings and
  errors go to a `Console(stderr=True)` so stdout stays machine readable.
- `CliRunner` streams are not terminals: rich wraps at 80 columns, so print
  paths and JSON with `soft_wrap=True` or `click.echo`.

## Testing conventions

- Grounding rules change in `text.py` first, with a unit test in
  `tests/test_text.py`.
- Extractor tests script the model with `tests/scripting.py` helpers
  (`located`, `extracted`, `repaired`) and assert on `stats` and `warnings`.
- CLI tests use `click.testing.CliRunner`, inject the LM with
  `obj={"lm": ...}`, and monkeypatch `blog2recipe.cli.extract_recipe` /
  `configure_lm` when the pipeline itself is not under test.
- No test hits the network. A live check is
  `uv run blog2recipe --debug-dir debug -v <url>` with a real provider key.
