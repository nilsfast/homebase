# Architecture

homebase is one Python process. It reads `schema.yaml` at startup and when it is saved on the Settings page, keeps all data in one JSON file, and renders HTML on the server. htmx swaps page fragments in the browser; there is no front-end build, and scripts and fonts are served from `server/static/`. The one exception is FastAPI's `/docs` page (see [HTTP API](#http-api)).

```
browser ── HTML / htmx ──┐
homebase CLI ── JSON ────┼── FastAPI (server/) ── Schema (core/schema.py)
collector ── JSON ───────┘                     └─ Database (core/db.py) ── data/db.json
```

| Module | Purpose |
| --- | --- |
| `core/` | Schema and validation, storage, safe Markdown, configuration |
| `core/checkpoints.py` | Earlier states of database and schema as plain files |
| `core/schema_edit.py` | Changes the schema text and keeps its formatting |
| `server/api.py` | The app, its routers and the [guard](#cross-site-guard) |
| `server/settings.py` | The Settings pages and their API |
| `server/auth.py` | The login: passwords, sessions, tokens, who may ask for what |
| `server/static/settings.js` | The schema forms, the YAML editor, the checkpoint buttons |
| `server/inventory.py` | Record pages, search and JSON API |
| `server/docs.py` | Document pages and the API the editor saves through |
| `server/doctext.py` | Content items to Markdown with commands, and back |
| `server/files.py` | Uploads and serves [pictures](#pictures) |
| `server/trash.py` | The page "Recently deleted" |
| `server/static/app.js` | Command palette, pickers, editing a record in place, new record and delete with Undo |
| `server/static/editor.js` | The document editor, on CodeMirror 6 |
| `server/blocks.py` | Renders document content, live tables and record fields |
| `server/graphics.py` | Draws `{{chart}}` items as SVG and HTML; the start page's graphics |
| `server/static/blockbar.js` | The settings bar of live tables, values and charts, shared by editor and start page |
| `server/graph.py` | The graph page: which records belong in it, and where they go |
| `server/network.py` | The network graph: hosts, networks and the links between them |
| `server/static/graph.js` | `<hb-graph>`: zooming, and highlighting what needs what |
| `server/static/network.js` | `<hb-network>`: the same for the network graph, and where its nodes go |
| `server/static/graphics.js` | `<hb-graphics>`: changing the start page's graphics |
| `server/handbook.py`, `server/export.py` | Reader view; print page and PDF |
| `server/checks.py` | Works out all checks; the Checks page |
| `server/assessments.py` | Automatic names, the comparison on a subject's page, previous and next |
| `server/home.py` | Start page, with the report of the checks |
| `server/static/checks.js` | The buttons "Mark as reviewed" and "Renew"; `<hb-todo>` keeps the keyboard on the next task |
| `server/sync.py` | Merges what a collector reports |
| `server/timeline.py` | "Changelog": events from syncs, the owner's notes |
| `server/helpers.py` | Filtering, references, page context |
| `collector.py` | Reads Docker on a host; used by the CLI only |
| `cli/cli.py` | `serve`, and an HTTP client for everything else |

## Startup

`homebase serve` puts its options into `HOMEBASE_*` environment variables, then starts uvicorn. Importing `core/config.py` reads them and creates `schema`, `db` and `templates`. Anything that imports the server, including tests, must set the variables first.

`save_schema()` and a restore swap the content of the one `schema` object (`schema.__dict__ = new.__dict__`), because every module imports it by name. So no module may keep parts of it, such as an `EntityDef`, a list of type names or a value worked out from them: read them from `schema` on each request.

The CLI downloads `/api/schema` and builds its entity commands and flags from it.

## Storage

[TinyDB](https://tinydb.readthedocs.io) stores one table per entity type, plus `_documents` (`db.docs`), `_syncs` (`db.syncs`: the last report per source and host), `_meta` (`db.meta`: the last export and the start page's graphics), `_trash` (`db.trash`: deleted rows) and `_events` (`db.events`: the timeline). Ids are integers, unique within a table.

The file is parsed again only when it has changed. Reads go past TinyDB and copy only the rows they return; writes go through TinyDB, which gets copies, so a failed write changes nothing. Values inside a record are shared between reads: replace a list, never edit it in place.

Every write rewrites the file: to a temporary file, `fsync`, then `os.replace`. A crash leaves the old or the new data. One lock serialises all operations, and code holds `db.lock` around a read followed by a dependent write. The lock covers one process, so the server is the only writer.

An update merges into the stored record. A key set to `None` removes it.

A deleted record or document is kept in `_trash` for 30 days and can be restored with the same id, so links to it work again. It appears nowhere else: not in lists, links, search, counts or exports. Expired rows are removed at the next deletion. The page `/deleted` (`server/trash.py`) lists what can still be restored and can remove it for good (checkpoints made before still have it); an id stays used up either way. A restored handbook stops being the handbook if another one was made meanwhile. A restored record whose container a sync has already added again comes back without its link to the collector (`_source`), so the two do not claim the same thing; delete the new one and the next sync adopts the restored one.

Record keys starting with `_` are set by the server only; the API drops them from requests. `_created` and `_updated` are timestamps. Collected records also have:

```json
"_source": {"source": "docker", "host": "nas", "key": "media/jellyfin",
            "fields": ["image"], "label_fields": ["description"],
            "last_seen": 0, "missing_since": null}
```

A document:

```json
{
  "title": "Restart guide",
  "description": "What to do after a power cut",
  "content": [
    {"type": "markdown", "content": "Check <homebase://host/1> first."},
    {"type": "query", "entity": "service", "where": {"status": "active"}, "columns": ["name", "host"]},
    {"type": "field", "ref": "homebase://host/1", "field": "ip"}
  ],
  "related_entities": ["homebase://host/1"],
  "handbook": true,
  "last_reviewed": "2026-12-27",
  "pinned": true
}
```

`text` items (`{"type": "text", "text": "..."}`) are plain text. At most one document has `handbook`. Documents with `pinned` are listed in the side bar.

### Pictures

Uploaded photos are files in `files/` next to the database, named after the SHA-256 of their content plus the extension of the detected type (`server/files.py`). The same picture twice is one file, and a file never changes. `POST /api/files` takes the picture as the request body, at most 10 MB; only JPEG, PNG, WebP and GIF, recognised by their first bytes (no SVG: it can run scripts). `GET /files/<name>` serves names of exactly that form, with a year of immutable caching. These are the only routes that take or give files.

Text refers to a picture by its path, `![Caption](/files/<hash>.jpg)`, so it survives a move of the server to another address. The Markdown renderer adds the caption and a link to the full size; the print page replaces the path with a `data:` URL, or says that the photo is missing.

The browser scales a picture down on a canvas before the upload, which drops EXIF data such as the GPS position. The server stores what it gets: a client of the API has to remove metadata itself.

Pictures that no text mentions any more stay on disk.

### Checkpoints

Pictures are not copied: they never change and are never deleted, so a restored text finds them. `core/checkpoints.py` keeps copies in `checkpoints/<id>/` next to the database: `db.json`, the schema file and `info.json`. A folder is built under a temporary name and renamed, and an id from outside is matched against a pattern before it becomes part of a path.

- **Daily:** the [guard](#cross-site-guard) calls `daily()` before any request that may change something, so there is no scheduler. If it fails, the failure is logged and the request goes on.
- **Before risky steps:** `create("schema")` before a schema is saved, and a `restore` one before a restore. If that fails, the step is refused.
- **Kept:** 30 `daily`, and separately 30 `schema` and `restore` together, so many schema edits cannot push out the daily ones. `manual` ones stay.
- **Restore** checks both files, makes a checkpoint, writes the schema (unless read-only) and then the database with `Database.replace_all()`, and puts the schema back if that write fails. `replace_all` also drops TinyDB's cached tables: they remember their next id, which may be taken in the restored data.

## Assessments

A type with `assessment` is an ordinary entity type. `Schema` adds the section with `subject` (a relation) and `assessed_on`; `server/assessments.py` names the record (`_auto_name` remembers the name, so that one a person wrote is left alone) and builds the comparison. The graph, connections and default charts leave assessments out. `/inventory/{type}/new` is a full questionnaire for them; `?subject=` fills the subject and `?_from={id}` takes over another one's answers.

`Schema.validate()` on create gives an omitted key its `default`, but not a key sent as `None`: the questionnaire sends `null` for a question left open.

## Changing the schema

`load_yaml()` (`core/schema.py`) keeps the data of the last two texts it parsed, keyed by the exact text, so a request reads the file's YAML at most once. Its result is shared: never change it. It uses PyYAML's Python loader, not libyaml, so that loading and `yaml.compose()` agree.

The pages share `templates/settings.html`. Their navigation is the side bar: `base.html` renders both the main one and `parts/settings_menu.html` (groups in `_navigation()`, `server/settings.py`), and `style.css` shows the second while `#main-content` holds a Settings page. It reloads itself after a schema change (`/settings/menu`). A phone has no side bar, so `/settings` lists the groups below the record types. After a change that needs no redraw, `settings.js` fetches only the parts that repeat a value: the head of the page and the lines of closed rows. Fields and types are reordered with the `move` change, by dragging or with buttons and menus.

Both ways of editing end in `save()` (`server/settings.py`): check, checkpoint, write, swap. A request carries the `version` (a hash of the file) it started from; if the file is different, also by hand, the answer is 409 with the present `text` and `version`. The file is replaced in one step, or written into if it cannot be replaced, as with a single file mounted into a container.

The forms send changes (`add`, `set`, `remove`, `move`, each with a path such as `["entities", "host", "label"]`). `apply_changes()` splices them into the text at the positions `yaml.compose()` reports, which leaves all other lines alone. The result must load as exactly the data the change describes; otherwise nothing is saved. A JSON schema is rewritten as a whole.

`effects()` counts what stored records would look like under the new schema. Nothing in the database is migrated or deleted; `FieldDef.can_show()` says whether a stored value still fits its field, and one that does not is shown as text.

## Editor

The document page is the editor. The server sends a readable version of the page, and `<hb-document>` replaces it with CodeMirror. Marks such as `**` are hidden unless the cursor is next to them, so the text on screen looks like the result.

- **One text.** `doctext.py` turns the content items into one Markdown text. A `query`, `field`, `chart` or `connections` item is a line like `{{table service status=active show:name,host}}`, `{{value host/1 ip}}` or `{{chart service by:status}}`. An item that cannot be written that way becomes `{{json {...}}}`, so opening and saving never loses anything. A command that cannot work stays in the text and shows its error.
- **Saving.** 0.8 seconds after the last key, and when the focus or the page is left. A save sends only the changed parts and the `version` (a hash) it started from. If the document changed elsewhere the answer is 409 with the current document, and the person chooses. Until the server confirms, the text is also in the browser's `localStorage`.
- **Live tables** come rendered from `GET /api/block`, which also writes the command line when a filter is changed by mouse.
- **Lists** keep their state in the address: `<field>=<value>`, `q`, `offset`, `_sort=field` or `-field`, `_show=field,field` and `_undocumented=1`. Unknown fields in `_sort` and `_show` are ignored. Cells are `<hb-field>`; `static/list.js` has the filter bar and the arrow keys.
- `static/codemirror.js` is a vendored bundle; `vendor/codemirror/` rebuilds it. `app.js` and `editor.js` are served as written.
- `static/d3-force.js` is one as well, from `vendor/d3-force/`. Only the network graph loads it.

### References

A relation with a fixed target stores the id (`1`). A `"*"` relation, `related_entities` and Markdown links store `homebase://host/1`; Markdown can also link `homebase://document/1`. Reverse links are found by scanning the other table. A new reference in a relation field must point to an existing record. Deleting a record leaves references in place; they show as "(deleted)".

## Content blocks

A `query` item is a saved filter, not a copy of data: it is run each time the document is shown or exported. Rendering never raises; a broken item becomes a short notice, because the handbook must always open.

`filter_records()` is the only filter implementation, used by list pages, the API, the CLI and live tables.

User text is escaped. `core/markdown.py` renders Markdown, including to-dos (`- [ ]`) and boxes (`> [!warning]`), with raw HTML off and `javascript:`, `file:` and `data:` links refused. The HTML of up to 4096 texts without `homebase://` links is cached; texts with such links are rendered every time, so they show present names.

### Charts

A `chart` item is drawn on the server with no JavaScript, so it is the same in the editor, the handbook and the PDF. `validate_block()` checks each option; whether the options fit together is checked when drawing, and a misfit shows as a notice inside the chart so that its settings stay usable. SVG carries plain colour attributes because WeasyPrint does not apply all of `static/graphics.css`, and every figure is also written as text. The start page's list is a list of command lines in `_meta`; without one, `default_lines()` suggests some. The last save wins.

## Graph

`/graph` is one picture of everything that needs something or is needed, read from left to right: if something stops, what is connected to its right stops too.

- **Connections** are only the `dependencies` section and a collector's `host_field`. Other relations, such as "covers" or "used by", do not say that one thing stops without the other, so they are left out.
- **Columns** follow from the connections: a record stands to the right of everything it needs. If records need each other in a circle, one link of the circle is ignored when choosing columns, but still drawn.
- **Frames** hold records with exactly the same connections, which share one line instead of having one each.
- **Placement** (`place()`) depends only on the data, so the picture stays the same between visits.

`connections()` lists all relations of one record, in both directions, by relation and type of record. It is used on record pages and for `{{connections}}` lines. The server writes everything out for the handbook and the PDF; in the app `<hb-links>` (`static/links.js`) turns it into a tree and gets further records from `/api/connections/{type}/{id}`.

Links to deleted records are skipped. Records that could have dependencies but have no connection are listed below the picture. The script only adds zoom and highlighting: moving the picture is ordinary scrolling, and the same connections are listed as text.

### Network

`/graph/network` draws hosts and networks as nodes and every link as an edge. Which types take part is [set in the schema](schema.md#network-graph). Several links between the same two records share one edge.

`<hb-network>` (`static/network.js`) places the nodes with [d3-force](https://d3js.org/d3-force): links are springs, nodes push each other away. The first picture is worked out before it is shown and is the same on every visit. Dragging a node pulls the others along; where it was dragged is not stored. Zooming and highlighting come from the class `Graph` in `graph.js`, which treats a host as needing its networks. Without JavaScript the page has the list only.

## Handbook, print and PDF

`/handbook` is the reader view: plain links, no JavaScript, no edit controls except what the owner needs to start.

`/handbook/print` is one self-contained page: the handbook, documents it links to or that belong to the listed records, the records it mentions, and when each host was last collected. `/handbook.pdf` is that page run through WeasyPrint (optional extra `pdf`). Links into the server become plain text there.

WeasyPrint may fetch only `data:` URLs. Document text is untrusted, so a picture address must not make the server read local files or internal services.

`homebase export` downloads the page or PDF, replaces the target file in one step, then records the export. There is no scheduler in homebase: cron and systemd timers already do that, and report failures.

## Checks

`run()` in `server/checks.py` turns plain data (records, documents, syncs, last export, time) into a list of `Check` objects; nothing about them is stored. A check has a number of things it looked at and a list of tasks. A task names the field that settles it, or a button (review, renew, link, delete, new assessment), and may be urgent. `/checks` shows the tasks and `/checks?only=<key>` all tasks of one check; the start page shows the counts and what is urgent.

Something never reviewed counts from `_created`, not `_updated`: a sync or a corrected typo is no review.

## Cross-site guard

The browser must not be usable by other websites. Requests other than `GET`, `HEAD` and `OPTIONS` are refused with 403 when `Sec-Fetch-Site` (or else `Origin`) shows that another site started them. Clients that send neither, such as the CLI, pass. Therefore a `GET` must never change anything. This covers the forms of the login too. The same middleware then asks [the login](#login), and makes the daily [checkpoint](#checkpoints) before an accepted request of this kind. `HOMEBASE_ALLOWED_HOSTS` limits the accepted `Host` names, against DNS rebinding.

Responses are compressed (gzip, level 1) for clients that accept it. Pages hold no secrets; before one does, such as a CSRF token, compression has to be reconsidered (BREACH). A new token is the whole of its answer, with nothing an attacker chose next to it.

## Login

`server/auth.py`. The middleware calls `check()` before routing, and everything is refused that it does not allow, unknown addresses and `/docs` included.

| Who | May |
| --- | --- |
| Anybody | `/login`, `/setup`, `/static/*`, `/health` |
| Owner (session) | Everything |
| Reader (session) | `GET` of `/handbook…`, `/handbook.pdf`, `/files/*`; `POST /logout` |
| Token `full` | Everything but `/settings/login`, `/settings/tokens` and `/api/access/*` |
| Token `sync` | `POST /api/sync/*` |

Refused: a browser is sent to `/login?next=…` (303), htmx gets 401 with `HX-Redirect`, the API and scripts get 401 or 403. Only a request whose `Accept` names HTML is redirected, so that a script never saves the login page as its result.

`auth.json`, next to the database, holds scrypt hashes of the passwords and SHA-256 of session ids and tokens. It is created with mode 0600, replaced in one step and read again when it changes. A file that cannot be read locks every request with 503. A session lasts 30 days and is renewed at most once a day; a token's "last used" is written as often. These two writes can happen on a `GET`. Failed passwords are counted in memory, per client and for all together. Without a password every page leads to `/setup`.

## Collector

1. `collect_docker()` returns every container as `{key, facts, labels}`, or raises `CollectorError` and nothing is sent. A partial list would mark the rest as missing.
2. `POST /api/sync/{source}` matches items by (source, host, key), or adopts a hand-made record with the same title.
3. Every field has one owner. A label wins over a fact; neither overwrites what a person wrote. Fields they own are read-only.
4. Records not in the report get `missing_since`. Nothing is deleted, so a host that is briefly off loses no documentation.

Hosts push, homebase does not pull: access to a Docker socket amounts to root, and homebase should not hold the keys to your hosts. Only `homebase.*` labels are sent, because other labels and environment variables often hold secrets.

## Timeline

A sync compares what it is about to write with what is stored, and adds events to `_events` in one write: at most one each for what appeared, went missing or came back, and one per record with changed facts. The first sync of a host is a single event.

- **Not recorded:** run-state, which flaps; the host link; edits by hand; and fields a host has not reported before (`fields` in its `_syncs` row), because a fact added to the mapping is no change on the host.
- **Not noticed:** an update behind an unchanged tag such as `:latest`. The collector sends the image name only.
- **Limits:** the newest 1000 automatic events are kept (`KEEP`), since every save writes the whole file. Notes never expire. A deleted note goes to `_trash` like everything else.
- **Names** of records are copied into the event, so it can be read after the record is deleted. The host is stored too: a host's timeline includes what happened to records on it at the time.

## Pages

Page templates extend `base_template`, which `_base_context()` sets to `base.html` for a normal request and `_shell.html` for an htmx request, so one URL works as a link and as a fragment.

## Scripts

`app.js` is the contract between templates and behaviour:

- `[data-refresh]` regions and `<hb-field>` elements are fetched again after a save (`refreshPage`).
- `data-action="restore"`, `"purge"` and `"empty-trash"` are the buttons of `/deleted` (`list.js`). Purging, like deleting a checkpoint (`askForGood`), asks first.
- Side bar rows with `data-page` are also listed by Ctrl+K and the phone's More menu (`sidebarPages`).
- The theme (`setTheme` in `frame.js`) is `data-theme` on `<html>`, kept in the browser; without it the system decides. The handbook always follows the system.
- `data-action="new"` (`data-kind`, `data-prefill` as JSON), `"delete"` (`data-url`, `data-name`, `data-next`) and `"palette"` on a button or link; pages add their own to `actions`.
- After the schema is saved, `schemaChanged()` forgets the cached `getSchema()` and sends `hb:schema` on `document`; the side bar's record types (`/settings/sidebar`) reload on it.
- The new-record dialog is `/inventory/{type}/new` loaded as a fragment. The form announces success with a cancelable `hb:created` event.

## HTTP API

FastAPI serves interactive API documentation at `/docs`. That page loads its scripts from a CDN, so it is the only page that needs the internet. Every endpoint but `GET /health` requires [a login](#login) or a token (`Authorization: Bearer …`).

| Method and path | Purpose |
| --- | --- |
| `GET /api/schema` | The parsed schema |
| `PUT /api/settings/schema` | Save the file, `{"text", "version"}`; returns `version`, `previous` and `effects`; 403 if read-only, 409 if `version` is outdated, 413 over 1 MB, 422 if not a valid schema |
| `PATCH /api/settings/schema` | Save changes from the forms, `{"changes", "version"}`; also returns the file's `data` and `types` |
| `POST /api/settings/schema/check` | `{"text"}`; returns `error` or `effects` |
| `POST /api/settings/checkpoints` | Make a checkpoint, `{"name"}`; returns its `id` |
| `POST /api/settings/checkpoints/{id}/restore` | Restore; returns `before` (the checkpoint to undo with) and `schema_restored`; 404 or 422 if it is gone or damaged |
| `DELETE /api/settings/checkpoints/{id}` | Delete a checkpoint for good |
| `GET /settings`, `/settings/type/{name}` | Settings: the record types, one type. HTML |
| `GET /settings/tags`, `/settings/general`, `/settings/checks`, `/settings/collector`, `/settings/checkpoints`, `/settings/yaml` | The other Settings pages, HTML |
| `GET /settings/menu` | The side bar's Settings entries, HTML |
| `GET /settings/sidebar` | The side bar's record types, HTML |
| `GET /api/inventory/{type}?q=&limit=&offset=&<field>=<value>` | List, search, filter; `limit` is 20 by default; unknown field gives 422 |
| `POST /api/inventory/{type}` | Create, JSON body |
| `GET`, `PUT`, `DELETE /api/inventory/{type}/{id}` | Read, update (merges, `null` clears), delete |
| `POST /api/inventory/{type}/{id}/restore` | Undo a deletion; 404 if there is nothing to restore |
| `GET /api/inventory/{type}/{id}/related/{type}` | Linked records, both directions |
| `POST /api/sync/{source}` | `{"host", "items"}` from a collector; returns counts and warnings |
| `GET /api/timeline?record=&limit=` | What changed, newest first; `record` is a title, `host/1` or a `homebase://` link |
| `POST /api/note` | `{"text", "record"}`; `record` is optional; 404 or 409 if not exactly one record has that title |
| `DELETE /api/note/{id}`, `POST /api/note/{id}/restore` | Delete a note, and undo that |
| `POST /api/document` | Create a document, form fields; `markdown` is the text |
| `GET /api/document/{id}` | Title, description, `markdown`, `related`, `version` |
| `PUT /api/document/{id}` | Save the given parts (`title`, `description`, `markdown`, `related`, `pinned`, `last_reviewed`), JSON; 409 if `version` is outdated |
| `DELETE /api/document/{id}` | Delete a document |
| `POST /api/document/{id}/restore` | Undo a deletion; 404 if there is nothing to restore |
| `DELETE /api/deleted/{table}/{id}` | Remove one deleted entry for good (`table` is the type, or `_documents`) |
| `DELETE /api/deleted?before=` | Remove for good everything deleted up to that timestamp |
| `GET /api/block?line=` or `?item=` | A command as `line`, `item` and `html`; 422 with a readable reason |
| `GET`, `PUT /api/graphics` | The start page's graphics; `{"lines": [...]}` saves them, `{"lines": null}` returns to the suggestions |
| `GET /api/links` | Names of all records and documents, for pickers |
| `GET /api/search?q=` | The same entries, only those containing the text, with `match` saying where |
| `POST /api/handbook` | Create the handbook from the template, or return its id |
| `POST /api/document/{id}/handbook` | Make this document the handbook |
| `GET /document/sidebar` | The side bar's documents, HTML |
| `GET /graph`, `/graph/network` | The graph pages, HTML |
| `GET /checks?only=` | The Checks page, HTML; `only` is the key of one check |
| `GET /api/connections/{type}/{id}` | A record and its connections by kind |
| `GET /handbook`, `/handbook/document/{id}`, `/handbook/record/{type}/{id}` | Reader view |
| `GET /handbook/print` | Printable page; 404 without a handbook |
| `GET /handbook.pdf` | PDF; 501 if WeasyPrint or Pango is missing |
| `POST /api/export/recorded` | Note that an export was saved |
| `POST /api/files`, `GET /files/{name}` | Upload and serve [pictures](#pictures) |
| `GET`, `POST /login`, `/setup`, `POST /logout` | The login's forms |
| `GET /health` | `ok` if the database can be read; for the Docker `HEALTHCHECK` |
| `GET /settings/login`, `/settings/tokens` | Settings, "Access", HTML |
| `POST /api/access/password`, `/api/access/reader`; `DELETE /api/access/reader` | Change the passwords |
| `POST /api/access/logout-everywhere` | End all sessions |
| `POST /api/access/tokens`; `DELETE /api/access/tokens/{id}` | New token (`{"name", "scope"}`, returns `token` once), revoke |

A record that fails validation returns 422 with `{"detail": {"field": "reason"}}`; the settings endpoints give `detail` as a sentence.

## Releases

Merging the release-please pull request on `main` tags the version and publishes
to PyPI and ghcr.io. See [Releasing](releasing.md).
