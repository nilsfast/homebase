# homebase

> [!WARNING]
> This project is in early development. Expect breaking changes and missing features.

[![PyPI version](https://badge.fury.io/py/homebase-server.svg)](https://badge.fury.io/py/homebase-server)

homebase keeps track of what runs in your homelab and how to look after it. You describe your hardware and services once, link them together, and write documents next to them: for your future self, and for the people who may one day have to deal with your setup without you.

## What it does

- **Inventory you define.** Entity types and their fields come from a [YAML file](docs/schema.md), not from the code. The example has services, hosts and capabilities; you can add domains, subscriptions or anything else.
- **Links between things.** A service points to its host, and the host page lists its services. Lists can be searched and filtered.
- **A dependency graph**, read from left to right. Select a record to highlight what it depends on and what requires it.
- **A network graph**: which hosts are on which networks, and [with which address](docs/schema.md#network-graph).
- **Documents.** You write on the finished page: no edit mode, no Save button. Type `/` for headings, boxes, tables and live lists from your inventory, `[[` to link a record. See [Writing](docs/writing.md).
- **Records.** Click a value to change it. Every change can be undone from the message that confirms it.
- **Settings.** Edit entity types in the browser, as forms or YAML, and restore database and schema from [checkpoints](docs/deployment.md#checkpoints).
- **Assessments.** Answer the same questions about a record again and again, such as a risk review, and [compare the answers](docs/schema.md#assessments) over time.
- **Ctrl+K** jumps to any record, document or action.
- **A handbook** for whoever has to step in when you cannot be asked, readable on screen, on paper and as a PDF.
- **Facts that update themselves.** A [collector](docs/collector.md) reads the Docker containers on your hosts.
- **A changelog**: a timeline of new, vanished and updated containers, with your own notes from the web page or the terminal.
- **Checks** that find what is out of date, missing or contradictory: renewals, vanished or undescribed services, things that depend on something retired, critical services without a backup, documents nobody has reviewed. Each one is settled on the same page. See [Checks](docs/schema.md#checks).
- **A start page** with the handbook, a report of all checks and charts of your choice.
- **Web interface, JSON API and command line.** All use the same data.

There are no user accounts, only an owner password and an optional reader password. See the [roadmap](ROADMAP.md) for plans and known bugs.

## Install and run

The package `homebase-server` on PyPI lags far behind: at the moment it is a placeholder that does not contain the app. Install from this repository.

```bash
git clone https://github.com/nilsfast/homebase.git
cd homebase
```

### With pip

You need Python 3.14 or newer.

```bash
python3.14 -m venv .venv
.venv/bin/pip install '.[pdf]'
.venv/bin/homebase serve
```

homebase reads `schema.yaml` from the folder you start it in, and creates it from the [example](schema.yaml) if there is none. The PDF export also needs the Pango library, see [Running homebase](docs/deployment.md).

### With Docker Compose

```bash
docker compose up -d --build
```

Either way, open <http://localhost:8000> on the same machine. To reach it from elsewhere, read [Running homebase](docs/deployment.md) first.

### Settings

| Option | Environment variable | Default |
| --- | --- | --- |
| `serve --host` | `HOMEBASE_HOST` | `127.0.0.1` (this machine only) |
| `serve --port` | `HOMEBASE_PORT` | `8000` |
| `serve --schema` | `HOMEBASE_SCHEMA_PATH` | `schema.yaml` |
| `serve --db` | `HOMEBASE_DB_PATH` | `data/db.json` |
| `--api` | `HOMEBASE_API_URL` | `http://localhost:8000/api` |
| | `HOMEBASE_ALLOWED_HOSTS` | not set: any name is accepted |
| | `HOMEBASE_PASSWORD`, `HOMEBASE_LOGIN` | see [Login](docs/deployment.md#login) |
| `--token` | `HOMEBASE_TOKEN` | not set |

`HOMEBASE_ALLOWED_HOSTS` is a comma-separated list of the names you open homebase under, without port. `localhost` and `127.0.0.1` always work. The Docker image has its own defaults, listed in [Running homebase](docs/deployment.md#settings).

### Before you rely on it

- **Choose a password on the first start.** The first visit leads to `/setup`. Under Settings, "Login", you can add a second password that only opens the handbook. homebase is made for a home or private network: do not expose it to the internet. [More](docs/deployment.md#login).
- **Do not store passwords in it.** Write down where the password manager is and how to get in, not the passwords.
- **Back up the database and your `schema.yaml`.** Everything you enter is in one file, `data/db.json` (`/data/db.json` in Docker). It can be copied while homebase runs. Checkpoints are on the same disk and are no backup.
- **Keep a copy of the handbook somewhere else.** A PDF that only exists on the server is lost with the server.

## The handbook

One document is the starting point for someone who did not build the setup. The start page has a button to create it from a template: who to call, what can be switched off, where the photos are, what costs money, how to get into the password manager, and what the devices are. Each section says what to write. You can also mark a document of your own as the handbook.

The reader view at `/handbook` has no edit buttons and no jargon. Entity types with the [`handover` section](docs/schema.md#ready-made-sections) add plain questions to their records, such as "What happens if it is switched off?", and the template shows the answers in tables. [Capabilities](docs/schema.md#capabilities) such as Photos or Heating say which services they need and what to do instead while they are down.

To print it, open `/handbook/print` and use your browser, or export it:

```bash
homebase export handbook.pdf    # needs the [pdf] extra (included in Docker)
homebase export --html handbook.html
```

[Running homebase](docs/deployment.md) shows how to do this every week.

## Command line

The commands talk to a running server and follow its schema, so your own entity types show up as commands. After a pip install, the command is `.venv/bin/homebase`; with Compose, put `docker compose exec -e HOMEBASE_TOKEN homebase` in front. The commands need a token from Settings, "Tokens", in the variable `HOMEBASE_TOKEN`; `homebase password` sets a forgotten owner password.

```bash
homebase schema                                  # which entity types exist
homebase host create pve1 --ip 10.0.0.10         # add a record
homebase service create jellyfin --host 1        # link it to host 1
homebase service create sonarr --depends-on host/1,service/1
homebase service list
homebase service list --status active            # enum and yes/no fields have their own flag
homebase service list --where host=1 --q jelly   # any field, and text search
homebase service get 1 -o json
homebase service update 1 --status active
homebase service update 1 --status ""            # clear a field
homebase service delete 1
homebase sync docker --dry-run                   # show this machine's containers
homebase sync docker                             # send them to the server
homebase note pve1 "moved DNS to the Pi"         # write down what you changed
homebase timeline pve1                           # what changed there, newest first
```

For a server on another machine, set `HOMEBASE_API_URL=http://server:8000/api` or pass `--api` before the command. `homebase host create --help` lists the fields.

## Documentation

- [Writing](docs/writing.md): keys, live tables, boxes
- [Running homebase](docs/deployment.md): Docker, pip, reverse proxy, backups, scheduled export
- [Docker collector](docs/collector.md): what it reads, Compose labels, timers
- [Schema reference](docs/schema.md): define your own entity types
- [Architecture](docs/architecture.md): how the code works, and the HTTP API
- [Roadmap](ROADMAP.md): known bugs and planned features

## Development

```bash
uv run homebase serve --reload --db /tmp/homebase-dev.json
uv run pytest
```

[AGENTS.md](AGENTS.md) has the conventions, for both people and coding agents. [Releasing](docs/releasing.md) is for maintainers.

## Licence

[MIT](LICENSE). Bundled files have [their own licences](src/homebase/server/static/THIRD-PARTY-LICENSES.txt).
