# Paperstack — agent instructions

## Knowledge graphs (use before Grep/Glob/Read)

This project keeps two knowledge graphs. They do not overlap:

| Graph | Covers | Interface |
| ----- | ------ | --------- |
| **code-review-graph** | Code structure only — Tree-sitter parse of the TS/TSX/JS/Python sources: calls, imports, inheritance, test coverage | MCP tools (`mcp__code-review-graph__*`) |
| **graphify** | Any input, including what code-review-graph cannot see — `docs/design/`, `docs/plans/`, root `*.md` design notes, papers | `/graphify` skill, `graphify query "..."` |

Both are optional. Nothing in the build, tests, or CI depends on them — skip this
section entirely and Grep/Read as usual if you would rather not install them.

Fresh clone, if you do want them:

```bash
pipx install code-review-graph        # provides `code-review-graph`, `crg-daemon`
pipx inject code-review-graph igraph  # else community detection silently
                                      # degrades to grouping nodes by directory
pipx install graphifyy                # provides `graphify`

code-review-graph build               # required once: the graph is gitignored,
                                      # so a clone arrives with no graph at all
```

`.mcp.json` already registers the MCP server, so `code-review-graph install` is
**not** needed for that. Run it only to set up the platform hooks, and note it is
idempotent only because `CLAUDE.md` carries its marker comment — see the note
there before editing that file.

### code-review-graph

**Use the code-review-graph MCP tools BEFORE Grep/Glob/Read when the question
is about code.** The graph is cheaper in tokens and gives structural context —
callers, dependents, test coverage — that file scanning cannot.

| Tool | Use when |
| ---- | -------- |
| `detect_changes_tool` | Reviewing code changes — gives risk-scored analysis |
| `get_review_context_tool` | Need source snippets for review — token-efficient |
| `get_impact_radius_tool` | Understanding blast radius of a change |
| `get_affected_flows_tool` | Finding which execution paths are impacted |
| `query_graph_tool` | Tracing callers, callees, imports, tests, dependencies |
| `semantic_search_nodes_tool` | Finding functions/classes by name or keyword |
| `get_architecture_overview_tool` | Understanding high-level codebase structure |
| `list_communities_tool` | Finding clusters of related code |
| `refactor_tool` | Planning renames, finding dead code |

Fall back to Grep/Glob/Read **only** when the graph doesn't cover what you need —
non-code files, string literals, config, and anything outside the parsed
languages are legitimate reasons.

The MCP server is wired up in `.mcp.json`, so a fresh clone picks it up. Run
`code-review-graph install` once per machine to add the SessionStart/PostToolUse
hooks that report status and keep the graph current; both auto-detect the repo
from the working directory, so never pass a hardcoded `--repo`.

**Check freshness before trusting it.** Hooks can be absent, and a branch switch
invalidates the build. Call `list_graph_stats_tool` first: if `head_matches_build`
is `false`, or `last_updated` is old, refresh before relying on the results:

```bash
code-review-graph update --repo .        # incremental, only changed files
code-review-graph build  --repo .        # full re-parse, if the graph looks wrong
```

`semantic_search_nodes_tool` uses FTS5 keyword matching by default, which needs no
extra setup. True vector search is opt-in and requires running `embed_graph_tool`
first; the `local` provider needs `pipx inject code-review-graph
"code-review-graph[embeddings]"`, while the `openai` / `google` / `minimax` /
`voyage` providers need only their API-key env vars.

### graphify

Reach for graphify when the question spans **docs, plans, and design rationale**
rather than call graphs — "why was this designed this way", "what does the plan
say about X", "how do these documents relate". Output lands in `graphify-out/`
(gitignored). If `graphify-out/graph.json` exists, query it directly rather than
rebuilding:

```bash
graphify query "how does auto-highlight work"
graphify . --update                      # incremental re-extract
```

## Runtime configuration

Some configuration is **editable at runtime from `/admin` and stored in the
database**, not in code. Editing the Python constant changes only the cold-start
fallback — a seeded database keeps serving its own value.

| What | Live source | Code fallback |
| ---- | ----------- | ------------- |
| LLM model catalog (the Paperstack models only; there is no BYOK catalog) | `llm_models` table | `app/constants/models.py` |
| Per-tier daily credit budget | `tier_quotas` table, `feature='daily_credits'` | `QUOTA_CREDITS_DAILY` / `QUOTA_PAID_CREDITS_DAILY` in `config.py` |
| Per-tier room for papers in our storage | `tier_quotas` table, `feature='storage_mb'` (MB of a million bytes, -1 is no limit) | `STORAGE_LIMIT_MB` / `STORAGE_PAID_LIMIT_MB` in `config.py` |
| Branded model aliases + pricing | `llm_models.provider` (OpenCode ↔ Claude), `upstream_model`, `fallback_model`, `credit_multiplier`, `min_tier` (all editable in the admin models UI) | the `FALLBACK_OPENCODE_MODELS` entries in `app/constants/models.py` (always OpenCode) |
| Claude thinking depth | `ANTHROPIC_EFFORT` / `ANTHROPIC_AGENT_EFFORT` in `app_settings` | the same fields in `config.py` |
| Curated tuning knobs | `app_settings` table | the matching `Settings` field |
| Agent chat harness | `AGENT_*` keys in `app_settings`; per-model capability in `llm_models.supports_tools` (toggle in the admin models UI) | `AGENT_*` fields in `config.py`; smoke-verified seeds in `app/constants/models.py` |
| The wire format each OpenCode model speaks (Chat Completions, Anthropic Messages, OpenAI Responses) | `upstream_model_formats` table: no row means chat; a refusal is detected for free and the format learned (`format_detection`); seeded with the six Go models probed on 2026-10-12; `none` (refused in all three) is the only state a picker locks; "Detect again" in the admin model panel forgets a row; `scripts/smoke_tool_calling.py --provider opencode --model <id>` saves what it detects, so running it on a model OpenCode just added pre-warms it | none: an empty table means every model is tried on chat first |

Branded models: the app-key catalog is three aliases, `paper-fast`, `paper-balanced` and `paper-smart`. Each row's `provider` and `upstream_model` say who serves it and as which model. `opencode` and `anthropic` form one **app-key pool**: users in app-key mode may hold either, the pool has one default, and a row moves between the two providers from `/admin`. `llm_service.resolve_app_model()` is the single point where branding stops and the provider protocol begins (it wraps `resolve_opencode_model()`). Every app-key call goes through it, so re-pointing PaperSmart at another model or provider in `/admin` needs no deploy and touches no user preference. Call sites still pass `provider="opencode"` for our key; inside `LLMService` a Claude row is served by Claude. Any Claude failure falls back silently to the row's `fallback_model` (an OpenCode upstream; null means `OPENCODE_FALLBACK_MODEL`) and then into the usual OpenCode ladder. Failures include API errors, refusals, a missing `ANTHROPIC_API_KEY`, and the monthly credit pool running dry. The Claude path never sends `temperature`, which the 5.x models reject; see `anthropic_adapter.py` for how history crosses that boundary. `LLMService.last_model` is always the id that went on the wire. `last_model_alias` is the branded id it was selected as: None when the two are the same, including on any fallback, whose target has no catalog row. `last_provider` is who actually answered. `usage_events` records all three. Never expose `upstream_model` or `provider` of a Paperstack model on a user-facing endpoint; `/settings/model-sources` deliberately omits both.

Bring your own key: there is no curated BYOK catalog. A user connects one OpenCode key (Go plan, Zen balance or both, detected when it's saved; `key_check_service`), and every model preference is a **source** plus a model: `paperstack` (the catalog above, on our keys and the daily credits), `opencode-go` or `opencode-zen` (the user's own key, any chat model that plan serves, picked from its public list via `upstream_models_service`). `api_key_service` resolves the pick; `LLMService` routes the user's picks to that plan's base URL with no alias resolution, no Claude hop and no fallback ladder, and their failures reach the user as a sentence (`provider_errors.own_key_error_message`). OpenCode serves each model in one native wire format and translates only some into the others, and the app speaks all three: Chat Completions, Anthropic Messages (the `anthropic` SDK pointed at OpenCode, `x-api-key` auth) and OpenAI Responses (`responses_adapter`, raw httpx, `store: false`). None of them is sent `temperature`. Every OpenCode attempt, ours or a user's, goes through `LLMService`'s format layer (`_call_opencode_at`, `_opencode_tool_round`, `_stream_opencode_at`): it speaks the model's learned format (`model_formats`, memory plus table, refreshed with the config cache) and, on `ModelProtocolUnsupported`, probes the other two for free (`format_detection`: empty requests with a zero output limit, which nothing runs on) and retries once. Only a model refused in all three is flagged in pickers; Google's format (Zen's Gemini models) isn't spoken. A tool round's own blocks or items ride on its assistant message tagged with the format, provider and model that produced them (`native_turns`), and go back verbatim only to that same model; anyone else gets the turn rebuilt from its OpenAI-shaped fields. On our key, a model refused everywhere, a refusal from a Claude model served by OpenCode, or a model that is gone (`Model is unavailable`, `isn't included in OpenCode Go`) falls back like a 5xx. Agent mode on a user's model needs an enabled catalog row with `supports_tools` served by the same upstream id. Embeddings always run on the server's `OPENCODE_API_KEY`, never a user's key. Telemetry records users' OpenCode traffic as `opencode-go` / `opencode-zen`, apart from our `opencode`. Rows that say `openrouter` are from before we stopped using it.

Credits: quota is one daily pool per tier, not five per-feature counters. A
call costs `(input_tokens + output_tokens) × credit_multiplier`, charged in
integer **millicredits** (1 credit = 1,000 weighted tokens, so a millicredit is
one weighted token). Charging is **gate-then-settle**:
`quota_service.check_credits` runs before the call and only asks whether the
balance is above zero; `usage_service.charge_and_record` deducts afterwards
from the tokens the provider actually reported. Nothing else works for a
streaming reply or an agent loop, where the cost is unknown until the call is
over. Three rules that are easy to break:

- **Pair the charge with the telemetry.** Every new LLM call site should use
  `charge_and_record`, not `record_usage_event` alone. A site that records
  usage it never charges is silent — the request succeeds either way.
- **BYOK is fully exempt.** A pick on the user's own OpenCode
  key is neither gated nor charged, on any tier. `key_mode == "app"` is the test — literally
  that, not `(key_mode or "app")`.
- **One gate does not cover N calls.** The overshoot is bounded to one request
  in flight only where a request is one provider call. Anything that loops —
  the agent harness, thorough auto-highlight, bulk summarize — must re-gate
  between calls, or the whole loop runs on a balance of one millicredit.

`deduct_credits` never commits: it rides the caller's transaction, but inside a
savepoint of its own, so a failed charge cannot leave that transaction aborted
and take the caller's next commit down with it. It is fail-open — a
credit-accounting bug must never break a reply that is already streaming — and
its UPDATE rolls a stale row over rather than skipping it, so a call that
outlives the UTC rollover is still charged. Failed calls (`status != "ok"`) are
recorded but not charged, otherwise a provider outage drains every user's
budget; the backstop against a client looping on failures is
`RATE_LIMIT_AI_GENERATION`, not the budget.

The agent loop commits each round's charge as it lands. The deduction takes a
row lock on `user_usage_quotas` that is only released at commit, so leaving it
pending for a multi-round turn blocks every other charge for that user until
`statement_timeout` cancels them — and a cancelled deduction is swallowed, so
those calls go unbilled. Tools run inside a savepoint for the same family of
reasons: a failing tool used to roll the whole session back, discarding the
turn's charges along with it.

Agent-chat specifics: `AGENT_CHAT_ENABLED` is the rollout kill switch
(defaults false — chat stays one-shot RAG until enabled). A conversation only
enters the agent loop when that flag is on *and* the resolved model's
`supports_tools` is true; everything else falls through to the classic path.
`supports_tools` seeds come from `scripts/smoke_tool_calling.py` — re-run it
before flipping models to true. `AGENT_TEXT_PROTOCOL_ENABLED` ships but has no
effect until the text-protocol rung (plan Task 7) lands.

Everything reads through `app/services/config_service.py`, which caches in
process. Two rules when touching it:

- **Reads are synchronous; refreshes are async.** The deepest consumers
  (`LLMService.call_llm` and the streaming methods) have no database session, so
  accessors must stay sync. The cache is filled at startup, after every admin
  write, and by a 60s background task.
- **Any new admin write must `await config_service.refresh(db)`.** Skip it and
  the edit lands in the database, shows up in the console, and never reaches the
  running app.

Never reintroduce module-level derived constants over the catalog
(`ALL_MODEL_IDS = {...}`) or default arguments that read one
(`model: str = DEFAULT_FREE_MODEL`). Both are evaluated once at import, and
consumers using `from ... import` copy the binding — the app then silently
ignores the database while the console reports success.

`ADMIN_EMAILS` is the only path to the first admin account; see
[DEPLOYMENT.md](DEPLOYMENT.md) § Admin console access.

`usage_events` is append-only LLM telemetry (one row per call: feature, model,
model_alias, key_mode, input/output/cached tokens, latency, status) backing
`/admin/dashboard`. All writes go through `app/services/usage_service.py`,
which does `db.add()` on the caller's session and never commits or flushes —
telemetry is fail-open and must never break a user-facing call. Token fields
are nullable: null means the provider reported nothing, which is not zero.
`model` is the upstream id that went on the wire; `model_alias` is the branded
id it was selected as, so "what did PaperSmart cost us" and "what did glm-5.3
cost us" stay separately answerable once a Paper* model is re-pointed.

## Code Style

Backend Python code is formatted and linted with **Ruff**, and it is enforced in
CI. Always run these before considering backend changes ready:

```bash
cd packages/backend
uv run ruff check .
uv run ruff format .
```

If you touch Python files, include the formatted changes in the same
commit/branch.

### Types and import rules

CI also runs these two:

```bash
cd packages/backend
uv run basedpyright      # types
uv run lint-imports      # which module may import which
```

- **Old code** is checked in basic mode. Its known errors are listed in `.basedpyright/baseline.json`, so only new errors fail. Never add to the baseline (`--writebaseline`) to get a change through; fix the error. When you fix an old one, run `uv run basedpyright` locally: it shrinks the baseline, and CI fails until that is committed.
- **New code** goes in `app/modules/<feature>/` (or `app/worker/`), which is checked in strict mode and never has a baseline.
- The import layers are in `pyproject.toml` under `[tool.importlinter]`. A module may only import from the layers below it. When you add the first package under `app/modules`, add it to the layers, plus a rule that keeps modules from importing each other's internals.

### Background jobs

Slow work runs in the worker (`python -m app.worker`, started by `pnpm dev`), never in the API: no `asyncio.create_task` in a route. To add a job:

1. Add a payload class to `app/modules/jobs/queue.py`. It holds ids only, never an API key or the content to work on: payloads are stored in the database.
2. Register its function in `app/worker/handlers.py`. It has to cope with running twice, because a job whose worker died is started again. It looks up the key, model and credits with `resolve_job_access`.
3. In the route, call `enqueue(db, job)` **before** `db.commit()`, so the job exists exactly when the change it belongs to does.

`is_active(db, job)` tells whether a job is waiting or running. Use that, not a timeout, to decide if a row that says `generating` is stuck. Only the worker indexes PDFs and only a child process reads them (`extractors/isolated.py`); everything else calls `ensure_indexed`, which waits.

A job that fails three times stays in the queue as `failed`, and `/admin/jobs` shows it with its error (`app/modules/jobs/failed.py`). A function should only let an error through that an admin has to look at. The worker empties PgQueuer's log once a day (30 days). Errors end up in logs, so never put text of a user into one.

The queue's tables belong to PgQueuer. When upgrading it, add a migration with the output of `pgq upgrade --plan`, or `tests/modules/test_jobs.py` fails.

### Sign-in

Two ways in, until the switch to the new app. The current site logs in under `/v1/auth` and sends a token with each request. The new app signs in under `/v2/auth` (`app/modules/auth`) and has a session cookie; the `sessions` table holds only a hash of it. `get_current_user` accepts both, so a route needs nothing special. Never make a `GET` route change data: with a cookie, other requests must come from our own pages (`require_same_origin`), but `GET` is not checked.

The new sign-in asks GitHub and Google only for name and verified email, and never touches `user_oauth_accounts.encrypted_*`: older papers are read with those tokens. They are empty for people who only used the new sign-in.

### Accounts

`app/modules/account` shows and deletes accounts. A request to delete waits 7 days (`users.delete_after`), then the `DeleteAccount` job removes everything. In the database, all of someone's data hangs on `users` with `ON DELETE CASCADE`: give every new table with personal data that too (a test checks it). Files go by folder (`u/<user id>/`), so store nothing of a user outside it.

`GET /v2/account/export` streams a ZIP file with everything someone made or added (`export.py`). It is written while it is sent, one paper at a time, and holds no database connection in between. When you add something that people make here, add it to the export too.

### Public pages

`GET /v2/about` (`app/modules/about`) says who runs this copy of Paperstack. It comes from `OPERATOR_NAME`, `CONTACT_EMAIL`, `HOSTING` and `SOURCE_URL`, and the api refuses to start for everyone (`APP_ALLOWED_EMAILS=*`) without them.

The new app shows it at `/privacy` and `/terms` (`packages/web/src/about`), which anyone can read. **The privacy page has to stay true.** Change it, and its date, when you store something new about people, send something to another service, or keep something longer.

### Library

`app/modules/library` serves the new app's library under `/v2`: one call returns everything a card shows. A paper added there starts with the name of its file as its title. The worker then reads its details (title, authors, year, DOI, page count) before indexing it, because the title is part of what gets indexed. `pages: null` means that hasn't happened yet. A card and its BibTeX entry have the same key (`cite_key`), whatever key the publisher's entry had.

There is no reranker. `vector_search_service` adds up similarity and matching words, and a search in a collection gives one paper at most half of the places while others have something to say (`_spread`).

Passages and questions are turned into vectors by one model, `qwen3-embedding-8b` with 1,024 dimensions, on OpenCode Go (`embedding_service.py`). Changing either means indexing every paper again.

The vector index covers all users' passages, and Postgres filters by user only afterwards. `hnsw.iterative_scan` in `app/db/engine.py` makes it keep looking until it has enough. Never turn it off: people with few papers would get no results.

### Highlights

`app/modules/reader` serves highlights and notes to the new app. They are in the current site's tables (`annotation_sets`, `annotations`), and both sites show them until the switch, so keep what is stored readable for `packages/frontend`:

- **Colours** are stored as the current site's hex values, but `/v2` uses names (`findings`, `methods`…), and the new app has its own shade for each (`--mark-…` in `styles.css`). `app/constants/colors.py` translates.
- **Boxes** (`rects`) are fractions of the page before it is turned, from the top left.
- **Automatic highlights arrive without a place**, as a quote and a page. The browser that shows the page finds the words and saves the boxes (`POST /v2/papers/{id}/highlights/places`). Until then `boxes` is empty.
- Never write `text_range` into an annotation's metadata: the current site then ignores the boxes and works them out again from its own offsets.

### Collections

`app/modules/collections` serves one collection to the new app. `GET /v2/collections/{id}` gives all its papers; the other answers only name them by id. What is written about a collection is in `collection_insights`, one row per `kind`, and the current site reads the same rows until the switch: add to a `payload` if you have to, but don't rename or remove anything in it.

- **The briefing** is two jobs, `synthesis` and `gaps`, and costs credits. The model calls papers `[1]`, `[2]`; `payload["papers"]` says which they are, and `/v2` puts the papers in those places. What was written before stays readable until the new text is there, also if writing fails.
- **Connections** (the lines on the map, and what to read next) come from one job, `BuildGraph`, and cost nothing. The new app starts it by itself when someone opens a page that needs it and `is_outdated` is true.
- **OpenAlex has some papers more than once**, and what is cited can be any copy. The job looks for copies by title (`find_copies`) and stores the references under the number of the paper that we have. OpenAlex also doesn't know every citation, so a missing line proves nothing.
- **State** comes from the queue: `writing` or `working` means that a job is waiting or running. A row that says `generating` without one was given up.

### Paper files

`app/services/pdf_files.py` is the only place that knows where a paper's PDF is: in our own bucket (`storage_key`), in its owner's GitHub repo or Google Drive (older papers), or nowhere (a linked paper). Read, store and delete through it, never through a storage backend or `app/modules/files` directly. The bucket is off until the four `FILES_*` settings are filled in, so both cases have to work. Tests turn it on with the `paper_storage` fixture.

`pdf_files.store` also checks that a file fits in its owner's storage (`storage_room.py`), and raises `StorageFullError`, which reaches the user as a sentence. Papers that are still in GitHub or Drive don't count, and copying them over is never refused.

A server-side request to an address that a user typed in, or that can lead anywhere (a DOI, a link on a page), goes through `fetch_external` or `open_external` (`app/core/external_fetch.py`). They check every redirect and refuse compressed answers. With `open_external`, also limit how much you read.

## API client

`packages/api-client` is the TypeScript client for our API. Everything in its `src/`, and `openapi.json`, is generated: never edit them by hand. After changing an endpoint or a schema, run this from the repo root and commit the result, or CI fails:

```bash
pnpm generate:api
```

A client function is named after the Python route function (`list_pdfs` becomes `listPdfs()`), so route function names must be unique across the whole app. Give every new endpoint a real response model: a bare `dict` reaches the client as an untyped object. Only the new app uses this client; the current site (`packages/frontend`) doesn't.

## The new app

`packages/web` is the new app: React, TanStack Router and Query, Tailwind. It runs beside the current site (`packages/frontend`) until the switch, on port 5174 in development. New screens go here. The current site only gets fixes.

- **Data:** call the API with `ask(client function, options)` from `src/api.ts`, never with `fetch`. It turns a failure into an `ApiError` whose message can be shown as it is. Queries used in more than one place are in `src/queries.ts`.
- **What is on screen belongs in the address** (view, sort, filter, search), so that Back, reload and a shared link work. `src/library/search.ts` shows how.
- **Addresses of the current site** lead to their page here (`moved` in `src/router.tsx`). People have them in notes and bookmarks, so they stay for good. Someone who has to sign in first gets to the page they wanted (`next` on `/login`).
- **Colours and fonts** come from the theme in `src/styles.css`, which has a light and a dark value for each colour. Never write a colour in a component: it would be wrong in one of the two.
- **Dialogs** use `src/ui/Dialog.tsx`, which is the browser's own `<dialog>`. Render one only while it is open.
- **No inline scripts or styles**, no `style` attribute in HTML, and nothing loaded from another site, fonts included: the content security policy in `packages/web/nginx.conf` blocks them, and only there, not in `pnpm dev`. React's `style` prop is fine.
- **Something that isn't there** (`isMissing` in `src/api.ts`: a 404, or a 422 for a broken address) gets the whole page, with `src/ui/Message.tsx`. An empty page would invite people to add to it.
- **The focus** must not get lost when something is deleted: `focusNeighbour` and `focusPage` in `src/ui/focus.ts`.
- **Tests** open the whole app at an address with a fake API (`openApp` in `src/test/app.tsx`) and find things by role and name, as a user does.

### The reader

`src/reader` shows a paper. Only `src/reader/pdf` knows pdf.js, and it knows nothing of React. The rest uses its `Pdf` (the file: its text and outline) and `PaperView` (the pages on the screen).

- pdf.js's own viewer draws the pages, scrolls, zooms and finds words. Components read what is on the screen with `useView(view, …)`, and draw highlights into a layer that `PaperView` adds to each page.
- **Links inside a paper** are followed by `PaperView` itself (`Links`). pdf.js's own way gives the focus to the page it leads to, which can be minutes later, while someone is typing a note.
- **Our layer is inside pdf.js's `.canvasWrapper`**, which is all it keeps when it draws a page again. Next to it, highlights would disappear for a moment with every zoom.
- **Places on a page** are always stored for the page as it is in the file. `turnBox` and `boxOnPage` in `boxes.ts` translate when it is turned.
- **Changes to highlights show at once** and are taken back if saving fails (`highlights.ts`). Use the hooks there, so that a new kind of change does the same.
- **Tests** replace `PaperView` and `openPdf`, because jsdom has no layout. Selecting text, marking with a finger and anything else that depends on where things are has to be tried in a browser.
- **pdf.js updates:** it comes with fonts, character tables and WebAssembly that only some PDFs need. `dataFiles.ts` lists them, and the policy in `nginx.conf` allows WebAssembly for them. After an update, open a PDF with a JPEG 2000 picture and one with Chinese text in the built image.

### Collections

`src/collection` is the page of one collection. Its Papers view is the library's list (`src/library/PaperBrowser.tsx`), which both pages use.

- **Queries** about a collection are in `queries.ts`, all under the key `['collection', id]`, which `refreshPapers` invalidates. They look again by themselves while something is being written.
- **The map** (`map.ts`) only calculates where cards and lines go, so it can be tested without a browser. What the map shows is in the list as well, which phones start with. Keep it that way: a drawing can't be read aloud.
- **Connections** are asked for once for each visit (`useConnections`). Asking again after every change would reshuffle the suggestions while someone is adding them.

### The assistant

- **The chat** (`src/chat`) is about a paper or a collection. It keeps its state in a `Chat` object that belongs to the open page, not to its panel, so an answer goes on while the panel is closed. Leaving the page stops it. A question that was stopped or failed stays in the chat without an answer, and "Ask again" sends it again.
- **Explain and Paraphrase** are messages in the paper's chat (`POST /v2/conversations/{id}/passages`). The words of the question are written twice, in `src/reader/passage.ts` and `app/modules/reader/passages.py`: change them together, or the question jumps when the answer is done.
- **Citations:** models only name a page (`[p.6]`). `citations.ts` turns that into a button and keeps the sentence before it, and `src/reader/evidence.ts` looks on that page for the sentence that shares the most words with it. If none fits well, it only goes to the page. Don't make it guess. Answers about a collection name the paper as well (`[BERT, p.1]`): `names.ts` finds it, or leaves the text as it is. The link to the reader takes the sentence along in the history state (`claim`).
- **Answers are untrusted.** They are shown with `src/chat/Markdown.tsx`: no HTML and no pictures, because loading a picture can tell its server what was asked.
- **Credits:** put `<ModelLine kind=…>` (`src/settings/ModelLine.tsx`) next to anything that costs credits. It says who answers and what is left, and lets people pick another model without leaving the page.

### Settings

`src/settings` is one page, `/settings`. It uses the current site's endpoints (`/v1/settings`, `/v1/profile`); only what an account signs in with and stores is new (`app/modules/account`). After a change to a key, call `refreshKeys`: keys decide which models there are and which pick is valid.

### The admin console

`src/admin` is under `/admin` and uses the same endpoints as the current site's console (`/v1/admin`). The route sends everyone else away, but the server is what protects it.

- **Changes** go through `useAdminChange`, which asks for everything again: a change by an admin can concern any page.
- **Usage:** `null` tokens mean that the provider didn't say, so show "—" and never 0. Cached tokens are part of the input, so take them out before adding the two up (`newInput`). Days are in UTC: write them with `utcDay`.
- **Charts** are `DayChart.tsx`, without a library. The `--series-…` colours in `styles.css` were checked for colour blindness and contrast on our cards, in both themes. Check again if you change them.
- **CSV files** are made with `asCsv`. People choose their own names, and it keeps a spreadsheet from running one as a formula.

## Testing

Run the relevant test suites before marking work complete:

```bash
# Backend
cd packages/backend && uv run pytest

# Frontend unit tests
pnpm --filter frontend test --run

# Frontend lint + build
pnpm --filter frontend lint
pnpm --filter frontend build

# New app
pnpm --filter web lint
pnpm --filter web test --run
pnpm --filter web build
```

Note: The Playwright end-to-end test suite was intentionally removed from this
project. Do not re-add it unless that decision is explicitly reversed.

## Licence

Paperstack is licensed under AGPL-3.0 (`LICENSE`), which also fits PyMuPDF, our AGPL PDF library. Check the licence of every new dependency: it must be compatible with AGPL-3.0 and allow commercial use. `pymupdf4llm` asks for `pymupdf-layout`, which only allows non-commercial use: `[tool.uv]` in `pyproject.toml` keeps it out, and `extractors/headings.py` and `extractors/tables.py` do its work. Never install it to improve extraction.
