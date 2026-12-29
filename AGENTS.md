# homebase

Self-hosted inventory and documentation for homelabs. Two audiences: the
homelabber who maintains it, and people who may have to understand the
setup without them. Anything the second group reads must be plain language and
must work when the server is gone (print, PDF).

FastAPI + Jinja2 + htmx + TinyDB, Python 3.14, managed with uv. There is no
JavaScript build step: the scripts in `server/static/` are served as written.
Only `codemirror.js` and `d3-force.js` are built, see `vendor/`.

## Commands

```bash
uv run pytest                              # all tests, a few seconds
uv run mypy src tests
uvx ruff@0.15.14 check src tests           # same version as pre-commit
uvx ruff@0.15.14 format src tests
uv run homebase serve --reload --db /tmp/homebase-dev.json
```

`data/db.json` is the owner's real inventory and is not in git. Never run
tests, experiments or migrations against it; pass `--db` or set
`HOMEBASE_DB_PATH`.

## Where things are

- `schema.yaml`: the user's entity types and collector mapping. Data, not code.
  Edited by hand or on the Settings page. The one in the repository root is also
  the example that ships in the package (`src/homebase/example-schema.yaml` links
  to it) and that `serve` copies on first start.
- `src/homebase/core/`: `schema.py`, `db.py`, `markdown.py`, `config.py`
  (the `schema`, `db`, `templates` singletons)
- `src/homebase/server/`: `inventory.py`, `docs.py`, `blocks.py`,
  `handbook.py`, `export.py`, `checks.py`, `home.py`, `sync.py`, `helpers.py`,
  `settings.py`, `assessments.py`, `auth.py` (login), `api.py` (the app and its
  request guard), `doctext.py`, `files.py` (photos), `graph.py`, `graphics.py`,
  `timeline.py`, `trash.py`; `core/checkpoints.py`, `core/schema_edit.py`
- `src/homebase/collector.py`: reads Docker on a host
- `src/homebase/cli/cli.py`: `serve`, `sync`, `export`, `note`, `timeline`,
  `password`, and entity commands built from the server's schema

Read `docs/architecture.md` before changing request flow or storage,
`docs/schema.md` before touching the schema format, and `ROADMAP.md` for known
bugs.

## Use what exists

- Filtering records: `filter_records` (`helpers.py`). Do not write another.
- Records of a live block: `query_records` (`blocks.py`).
- Document items to editor text and back: `to_text`, `to_items`,
  `parse_command` (`doctext.py`). The browser never parses a command itself.
- Documents that mention a record: `documents_about` (`helpers.py`).
- Any menu, list of choices or record picker: `pick()` (`static/app.js`). DOM
  from data: `h()`, which never treats text as HTML.
- Links, chips, field values, page head, notice, empty state in a template:
  the macros in `components.html`.
- Buttons that do something: `data-action="new|delete|palette"` (`app.js`).
- Filters and columns: `pickFilter`, `pickColumns` (`app.js`).
- A record's fields in the handbook and on paper: `record_fields` (`blocks.py`).
- Markdown: the `| markdown` filter or `markdown_html`. Its output is safe.
- Text to a field value (CLI, query string, label): `parse_text`
  (`core/schema.py`).
- Managed, missing, undocumented: `record_status`. Planned, active, deprecated,
  retired: `EntityDef.stage`.
- Anything the owner should look at: a `Check` in `checks.py`. The Checks page and
  the report on the start page both show it.
- Assessment types: `entity.assessment`, `Assessment.SUBJECT`/`DATE` and
  `Schema.can_be_assessed`; never their field names as text.
- Before anything that could lose data: `checkpoints.create()` (`core/config.py`).
- Putting a new schema into use: `save()` (`server/settings.py`, checks the
  version and makes a checkpoint), which calls `save_schema()`. Changing single
  entries of the text: `apply_changes` (`core/schema_edit.py`).
- Whether a stored value fits its field: `FieldDef.can_show`.
- In the browser after a schema change: `schemaChanged()` (`app.js`). A question
  before what cannot be undone: `askForGood` (`list.js`).

## Rules that are easy to break

- Entity types and fields come from `schema.yaml`. Never hard-code `service`,
  `host` or a field name in Python or templates.
- The schema changes while the server runs. Never keep parts of `schema` at
  import time or between requests.
- Schema text, labels included, comes from the network: it is untrusted.
- `core/config.py` reads the environment and opens the database on import. Set
  `HOMEBASE_*` before importing anything from `homebase.server`.
- The server is the only writer of the database. The CLI and collector use the
  API. Hold `with db.lock:` around a read and a write that depends on it.
- `update()` merges; an omitted key stays, a key set to `None` is removed.
- Keys starting with `_` are server-only. Drop them from client input.
- A referenced record may be deleted. `_resolve_relation` always returns three
  values, with `None` for type and id when there is nothing to link to.
- Typed relations store the integer id; wildcard (`"*"`) relations and document
  references store `homebase://<entity>/<id>`.
- Every request needs a login (`server/auth.py`), except what its allowlist
  names; a new route is refused to readers and `sync` tokens by itself. Do not
  widen the allowlist. `auth.json` stays out of the database, checkpoints and
  exports, and no password or token is ever logged.
- A `GET` must not change anything (only other methods are guarded against
  other websites). Add no endpoint that exposes secrets or
  files. The one exception is `server/files.py`: uploaded pictures, under names
  that are hashes of their content. No path from outside may reach the file
  system.
- User text is never `| safe` unless a renderer that escapes raw HTML made it.
- The PDF renderer may fetch `data:` URLs only.
- `/handbook` pages use plain links and forms: no JavaScript, no htmx, no
  jargon.
- Elsewhere, pages render both as full page and htmx fragment. Extend
  `base_template` from `_base_context()`, never `base.html`. Internal links
  have `href`, `hx-get`, `hx-target="#main-content"`, `hx-swap="innerHTML"`,
  `hx-push-url="true"`.
- After an htmx swap, page scripts run again. Do not add `document` listeners
  that pile up.
- Load no script or font from the internet; put it in `server/static/`.
- `collect_docker()` returns every container or raises `CollectorError`. A
  partial list marks the rest missing. It must not import `core.config` or the
  server, and only `homebase.*` labels may leave the machine.
- A new field type needs: `FieldType`, a validator, `_VALIDATORS`,
  `parse_text`, `value()` in `components.html`, `entity_form.html` (input and
  `submitForm`), `<hb-field>` in `app.js`, `_cell` and `_value` in `blocks.py`,
  and `_FIELD_METAVAR` in the CLI.
- Colours, text sizes and corners come from the tokens in `style.css`; no
  `style=` in templates. `tests/test_ui.py` checks this.
- Nothing asks "Are you sure?" if it can be undone: `deleteWithUndo`.
- `except A, B:` without parentheses is valid in Python 3.14. Leave it.

## Tests

All tests share one app and one database through the `base_url` fixture
(`tests/conftest.py`). Use unique names and never assume a table is empty.
`schema.yaml` there is a copy. A test that restores a checkpoint needs its own
database.

## Finishing a change

Run pytest, mypy and ruff. For a page change, also load the page directly and
through an htmx link. Add a test for non-trivial logic. Update `docs/` when
behaviour changes and remove fixed items from `ROADMAP.md`.

Branch from `develop`. Commits use `feat:` / `fix:` / `perf:` / `docs:` / `ci:`
prefixes; they decide the next version and the changelog. Releases are made by
release-please: never tag or change the version by hand. See
[Releasing](docs/releasing.md).
