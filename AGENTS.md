# AGENTS.md

Guidance for agents working in this repository. Everything below was observed in
the installed dependencies (`lightpanda 1.0.10`, `dspy 3.5.1`, `click 8.5`,
`rich 15`, `fastapi 0.170`, `starlette 1.11`, `uvicorn 0.58`); re-check it after
a dependency upgrade.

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
6. `web.py` serves the same pipeline to a browser: the static files in
   `static/` (vanilla HTML/CSS/JS, French, no build step) and `POST
   /api/extract`, which returns the `ExtractionReport` as JSON. `cli.py serve`
   runs it with uvicorn.

## Commands

```bash
uv sync                                   # install, including the dev group
uv run pytest                             # whole suite, no network needed (~2 s)
uv run pytest tests/test_extract.py -q    # one file
uvx basedpyright --level error --pythonpath .venv/bin/python src tests
uv run blog2recipe --help
uv run blog2recipe --input tests/fixtures/recipe_blog.html   # needs a real model key
uv run blog2recipe serve --port 8000                        # the web interface; /api/extract needs a real model key
uv build --out-dir /tmp/dist && unzip -l /tmp/dist/*.whl | grep static/   # the static files ship in the wheel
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
  extractor and CLI tests, plus `canned_report()` (a report without a model).
- `src/blog2recipe/static/` is served by `web.py` and shipped by `uv_build`
  like any other file under the module (nothing to declare); `Path(__file__)`
  locates it, so it works for editable and wheel installs alike.
- `asgi.py` at the repository root is Vercel's entry point: `tool.vercel.entrypoint`
  in `pyproject.toml` names it `asgi:app`, because Vercel resolves the module to a
  file of the repository (an installed module such as `blog2recipe.asgi` is
  rejected as "no matching module file"). It builds the application of `serve`
  from the environment, and stays outside the package.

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
- Predictors are keyword-only. `dspy.configure(lm=...)` **raises `RuntimeError`**
  from any thread but the first one that configured DSPy in the process
  (`dspy/dsp/utils/settings.py::_ensure_configure_allowed`; the owner thread is
  never reset, and in pytest it is the main thread). That is why
  `pipeline.extract_recipe` wraps its body in `dspy.context(lm=...)`, which any
  thread may use; never call `dspy.configure` from a worker thread.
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

## Gotchas: the web server (FastAPI, Starlette, uvicorn)

- **One worker thread.** `ExtractWorker` runs every extraction on a
  `ThreadPoolExecutor(max_workers=1)`; the endpoint is `async def` and awaits
  `run_in_executor`. A sync `def` endpoint would run on Starlette's threadpool
  and silently break the one-at-a-time guarantee
  (`test_extractions_run_on_a_single_worker_thread`). `max_pending` requests may
  wait for the thread; the next one gets `429` + `Retry-After`.
- `asyncio.wait_for` on the executor future only abandons the wait: the thread
  finishes the stale job before taking the next one, and the slot is released
  as soon as the client got its `504`.
- Route order: API routes and `/` are defined before `app.mount("/static", ...)`;
  a `Mount("/")` would swallow every route declared after it. `/` is an
  explicit `FileResponse`, `/static/*` a `StaticFiles(directory=STATIC_DIR)` that
  raises at `create_app` time when the directory is missing.
- One error shape. `ApiError(status, code, message, hint=..., extra=...)` raised
  in the endpoint is rendered by an `exception_handler` as
  `{"error": {...}}`; `RequestValidationError` is reshaped the same way with
  `400` and `code: "validation"`. FastAPI's loc for a body that is not JSON is
  `("body", 0)`: `_validation_message` keeps only the string parts of `loc`
  minus `body`, so that one reads `body: JSON decode error`. `HttpUrl`
  normalizes bare origins (`https://example.com` -> `https://example.com/`).
- `cli.py` imports `serve as web_serve` from `.web`, not `from . import web`:
  the latter is an import cycle for pyright because `main()` imports `cli`
  lazily. Tests monkeypatch `cli_module.web_serve`; uvicorn exits 3 on a busy
  port, which `serve` maps to exit 1.
- `serve` has no flags for the `[fetch]` settings: `WebSettings` reads
  `config.fetch` directly, and `apply_config` only fills the names present in
  `ctx.params`.
- `TestClient` runs the app on an anyio portal thread; `with TestClient(app)` runs
  the lifespan (which closes the worker), and two threads may share one client
  (the `429` test). `response_model=ExtractionReport` re-validates the pydantic
  report, so the JSON matches `render.to_json` exactly.
- The interface never interprets model text: `static/app.js` builds nodes with
  `textContent` only, and sets the source link's `href` only for http(s) URLs.
  `[hidden]` is forced to `display: none` in the stylesheet because `.status`
  sets `display: flex`.
- Printing: `@media print` at the end of `static/style.css` hides the header
  (title and tagline), the form, the status line and the evidence checkbox,
  drops every background, resets the text colours to the light palette and
  keeps `h2`/`h3` with what follows. Evidence still follows the checkbox. In
  their place a print-only `<footer>` (`display: none` on screen) ends the
  sheet with `blog2recipe · <address of this instance>`: `app.js` fills it
  from `window.location.origin` at startup, so it prints even before any
  extraction, and not at all without JavaScript since it stays `hidden`.
  Lightpanda cannot preview print media. Check with the real files: copy them
  as the server lays them out (`index.html`, `static/app.js`,
  `static/style.css`) into a directory, serve it with `python3 -m http.server`
  (`origin` is `null` under `file://`), stub `window.fetch` in an inline
  script before `app.js` to return a report and call `form.requestSubmit()`
  on `DOMContentLoaded`, then run
  `chromium --headless=new --disable-gpu --virtual-time-budget=3000 --no-pdf-header-footer --print-to-pdf=x.pdf http://127.0.0.1:PORT/page.html`
  and `pdftotext -layout x.pdf -`. Headless Chromium printed light colours
  even under `--force-dark-mode`, so the palette reset is for engines that
  carry the dark scheme into print and could not be checked there.

## Testing conventions

- Web tests (`tests/test_web.py`) inject a fake extractor through
  `create_app(settings, extract=fake)`; only the last one runs the real pipeline
  (fixture HTTP server + `ScriptedLM`) through the worker thread.
- `serve` is tested through `CliRunner` with `web_serve` monkeypatched, never by
  binding a port.

- Grounding rules change in `text.py` first, with a unit test in
  `tests/test_text.py`.
- Extractor tests script the model with `tests/scripting.py` helpers
  (`located`, `extracted`, `repaired`) and assert on `stats` and `warnings`.
- CLI tests use `click.testing.CliRunner`, inject the LM with
  `obj={"lm": ...}`, and monkeypatch `blog2recipe.cli.extract_recipe` /
  `configure_lm` when the pipeline itself is not under test.
- No test hits the network. A live check is
  `uv run blog2recipe --debug-dir debug -v <url>` with a real provider key.
