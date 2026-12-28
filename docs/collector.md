# The Docker collector

`homebase sync docker` looks at the containers on one machine and sends what it
finds to your homebase server, so that names, images, ports and states stay up
to date without typing them.

## What it does, and what it never does

It runs `docker ps` and `docker inspect` on the machine where you start it, and
sends for each container:

- name (the Compose service name, otherwise the container name)
- Compose project, which tells apart services with the same name
- image
- published ports, for example `8096:8096/tcp` or `127.0.0.1:8080:80/tcp`
- state (`running`, `exited`, ...)
- your `homebase.*` labels
- a stable key: `<compose project>/<compose service>`, otherwise the container
  name. A recreated container updates its record instead of adding a second one.
  Replicas of one service share one record.

It never:

- starts, stops or changes a container
- sends environment variables or any other label (they often hold passwords)
- sends a partial list. If Docker cannot be read completely, it sends nothing
  and exits with an error.
- deletes a record
- connects from the server to your hosts. Hosts push; homebase does not pull.

Skipped, because they are usually leftovers and not services:

- one-off containers (`docker compose run`)
- containers started with plain `docker run` that have no restart policy. To
  include one, give it a restart policy (`docker run --restart unless-stopped`)
  or any `homebase.*` label.

## Running it

Create a **host** record in homebase for the machine first. Then, on that
machine:

```sh
homebase --api http://server:8000/api sync docker --dry-run   # look first
homebase --api http://server:8000/api sync docker
```

The host name defaults to the machine's short hostname and must match the name
of the host record. If it differs, pass `--host-name NAME`.

The collector needs a token with scope `sync` (Settings, "Tokens", "New token"),
in the variable `HOMEBASE_TOKEN`:

```sh
read -rs HOMEBASE_TOKEN && export HOMEBASE_TOKEN
```

homebase by default listens only on `127.0.0.1`, so `server` works from other
machines only after you set that up: see [deployment.md](deployment.md). A
`--dry-run` sends nothing and needs no token.

The collector reads whichever Docker the `docker` command of that user talks to.
With rootless Docker or several Docker contexts, run it as the user who owns the
containers, or set `DOCKER_HOST`. Reading the wrong Docker looks like all your
containers vanished.

## Compose labels

The collector cannot know what a service is for. Write that next to the service,
in `compose.yaml`:

```yaml
services:
  jellyfin:
    labels:
      homebase.description: "Our films and series on the TV"
      homebase.if_off: "The TV app stops working. Nothing is lost."
```

`homebase.<field>` fills the field of that name in your `schema.yaml`. Labels
that match no field, or hold a value the field does not accept, are reported as
warnings. So are values of more than 10,000 characters. Changed labels take
effect when the container is recreated (`docker compose up -d`).

## Who owns a field

Every field has one owner, so nothing gets overwritten behind your back.

| Owner     | Which fields                              | Where you change it      |
|-----------|-------------------------------------------|--------------------------|
| labels    | fields set by a `homebase.` label         | `compose.yaml`           |
| collected | the facts listed in `schema.yaml` (below) | the container itself     |
| you       | everything else                           | the homebase web page    |

Label and collected fields are read-only in homebase. The collector does not
touch fields you filled in. If a label targets one of those, your text stays and
the run prints a warning; empty the field in homebase to let the label take over.

**Removing a label:** delete the line, run `docker compose up -d`, and wait for
the next run. The text stays, and from then on it is yours to edit in homebase.

**Ignoring a container:** add the label `homebase.ignore: "true"`. It is not
sent at all, so if it already has a record, that record is shown as missing.

## Missing and undocumented

- **Missing since:** the container was there before and was not in the latest
  run. The record and everything you wrote stay. It clears when the container
  comes back. A stopped container is not missing; it is listed as `exited`.
  A removed one (`docker compose down`) is missing.
- **Undocumented:** homebase knows the container exists, but nobody has said
  what it is for: all the `documentation` fields below are empty. Fill one in,
  by label or by hand.

## Changelog

Each run adds what it noticed to the page **Changelog**, and to the pages of
the record and its host: containers that appeared, went missing or came back, and
changed facts with the old and new value, or for a list, such as ports, what was
added and removed. An unchanged run adds nothing, and the first run of a host adds
a single line. A fact you add to `schema.yaml` later is filled in without an entry.

Good to know:

- **An update behind a tag such as `:latest` is not noticed.** The image name stays
  the same, and that is all the collector sends. Use version tags, or write a note.
- Starting and stopping is not listed. Nightly backups and crash loops would bury
  everything else; use a monitoring tool for that.
- homebase sees the difference between two runs, not what happened in between.
- A container without a fixed host port gets a new one at each start, and each
  one is listed as a change.
- Changes to a field you filled in by hand are not noticed.
- The newest 1000 entries are kept. Notes you write are never removed.

Add what a collector cannot know from any terminal:

```sh
homebase note nas "moved DNS to the Pi"
homebase note "power cut at noon"      # about no record in particular
homebase timeline nas                  # read it
```

## Which fields are filled: `schema.yaml`

The server's `schema.yaml` decides where the facts go:

```yaml
collector:
    docker:
        entity: service          # which entity type gets the records
        host_field: host         # relation that points to the reporting host
        fields:                  # found by the collector: your field
            name: name
            project: project
            image: image
            ports: ports
            state: state
        # A collected service is "undocumented" while all of these are empty
        documentation: [description, purpose, if_off]
```

Rename the right-hand side to match your own fields. Leave a line out if you do
not want that fact.

## Running it every 15 minutes

The collector needs to use Docker. **Membership in the `docker` group amounts to
root on that machine.** A separate user keeps the job tidy, but it is not a
security boundary.

homebase needs Python 3.14; [uv](https://docs.astral.sh/uv/) can fetch it. This
installs `/usr/local/bin/homebase` from the repository (needs `git`; the package
on PyPI is only a placeholder) and creates the user:

```sh
sudo env UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    "$(command -v uv)" tool install --python 3.14 git+https://github.com/nilsfast/homelab-docs.git
sudo useradd --system --no-create-home --groups docker homebase-collector
```

Put the token in a file only root can read:

```sh
sudo install -m 600 /dev/null /etc/homebase-token
sudoedit /etc/homebase-token      # one line: HOMEBASE_TOKEN=hb_...
```

### systemd

`/etc/systemd/system/homebase-sync.service`:

```ini
[Unit]
Description=Send Docker containers to homebase
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=homebase-collector
SupplementaryGroups=docker
EnvironmentFile=/etc/homebase-token
ExecStart=/usr/local/bin/homebase --api http://server:8000/api sync docker
TimeoutStartSec=5min
```

`/etc/systemd/system/homebase-sync.timer`:

```ini
[Unit]
Description=Run the homebase collector every 15 minutes

[Timer]
OnCalendar=*:0/15
Persistent=true

[Install]
WantedBy=timers.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now homebase-sync.timer
sudo systemctl start homebase-sync.service   # run once now
journalctl -u homebase-sync.service          # see what happened
```

### cron instead

`/etc/cron.d/homebase-sync`. The token file must then be readable by the user:
`sudo chown homebase-collector /etc/homebase-token`.

```cron
*/15 * * * * homebase-collector . /etc/homebase-token; export HOMEBASE_TOKEN; /usr/local/bin/homebase --api http://server:8000/api sync docker >/dev/null
```

`>/dev/null` hides the summary line of each run; errors and warnings are still
printed, and cron only tells you about them if it can send mail.

## Noticing failures

A collector that stops working leaves old data that looks current.

- The start page shows when each host was last synced. After two days without a
  sync this is an urgent task on the Checks page.
- A failed run exits with a non-zero code and says why. With systemd,
  `systemctl --failed` lists it, and you can add `OnFailure=` to the service to
  get a notification.
- Warnings do not fail a run: the exit code is still 0. They are printed, and the
  Checks page lists them for that host.
- A machine that is off cannot report anything, so check "last synced" from time
  to time.
