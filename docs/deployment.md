# Running homebase

homebase has a login. Out of the box it is also only reachable from the machine
it runs on. It is made for a home network or a private network (VPN): do not
expose it to the internet.

## Docker Compose

```bash
git clone https://github.com/nilsfast/homelab-docs.git
cd homelab-docs
docker compose up -d --build
```

Open <http://localhost:8000> on that machine. To update: `git pull`, then the
same `docker compose` command.

- `schema.yaml` next to `docker-compose.yaml` defines your entity types
  ([reference](schema.md)). Edit it on the Settings page, or by hand followed by
  `docker compose restart`. See [Changing the schema](#changing-the-schema). The
  image also contains the example, so it starts without the mount; that copy is
  read-only.
- The database is in the `data` volume, at `/data/db.json`.
- If you use a host folder instead, mount the whole folder to `/data`, **never
  the file `db.json` alone**: homebase replaces the file on every save. The
  folder must be writable by user 1000
  (`mkdir data && sudo chown 1000:1000 data`).
- To run as another user (`user:` in Compose), first give it the data:
  `docker compose run --rm --user root homebase chown -R 1234:1234 /data`.
- Command line, with a [token](#tokens-for-collectors-and-cron) in
  `HOMEBASE_TOKEN`: `docker compose exec -e HOMEBASE_TOKEN homebase homebase schema`.

## pip

You need Python 3.14 or newer and `git`. This installs from the repository; the
package on PyPI is only a placeholder.

```bash
python3.14 -m venv ~/homebase
~/homebase/bin/pip install 'homebase-server[pdf] @ git+https://github.com/nilsfast/homelab-docs.git'
```

The `[pdf]` part is for the PDF export and also needs Pango and a font. On
Debian or Ubuntu:

```bash
sudo apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core
```

Run `~/homebase/bin/homebase serve` in the folder that should hold your files. On
the first start it creates `schema.yaml` from the [example](../schema.yaml). A
schema named with `--schema` or `HOMEBASE_SCHEMA_PATH` must exist.

## Login

**First start:** every page leads to `/setup`, where you choose the owner
password (at least 10 characters). Whoever opens it first chooses it, so do this
before you make homebase reachable from other machines. To set it without the
page, start with `HOMEBASE_PASSWORD`; it only counts while there is no password.

**Updating an existing installation:** after the update you see `/setup` once.
No data changes. Then [make tokens](#tokens-for-collectors-and-cron) for
collectors, export jobs and your own command line: without one they get
"HTTP 401".

| Who | Gets |
| --- | --- |
| Owner password | Everything |
| Reader password (optional) | The plain reader view under `/handbook`: the handbook, print, PDF and photos, and from there every document and record, also ones the handbook does not link to. Nothing can be changed. Give it to family |
| Token `full` | What the command line needs: everything except passwords and tokens |
| Token `sync` | `homebase sync` only |

Passwords are changed under Settings, "Login", which also has "Log out
everywhere". A login lasts 30 days after the last visit. After a few wrong
passwords, further attempts have to wait a few minutes.

Passwords, logins and tokens are in `auth.json` next to the database, as hashes
only. It is not part of checkpoints or exports, so a restore never brings back an
old password or a revoked token. If the file is damaged, homebase stays locked
until you repair it, or delete it and choose a new password (tokens have to be
made again).

### Forgotten password

On the machine homebase runs on, as the user it runs as:

```bash
homebase password --db data/db.json        # pip
docker compose exec homebase homebase password  # Compose
```

This sets a new owner password and ends all owner logins. Tokens keep working;
revoke those you do not know under Settings, "Tokens".

### Tokens for collectors and cron

Settings, "Tokens", "New token". The value is shown once. Give it to the command
line as `HOMEBASE_TOKEN`, preferably from a file only the job's user can read:

```bash
# /etc/homebase-token, mode 0600
HOMEBASE_TOKEN=hb_...
```

`--token` works too, but other users of the machine can see command lines. A
collector needs a `sync` token, the [PDF export](#a-pdf-of-the-handbook-every-week)
a `full` one. This also applies on the homebase machine itself and in
`docker compose exec`.

### Your own login instead

If a proxy in front of homebase already checks who is there, start it with
`HOMEBASE_LOGIN=off`. Then whoever reaches homebase itself can change everything.
The only values are `on` (default) and `off`.

### https

Over plain http, passwords and the login cookie cross the network unencrypted.
Keep to your own network or VPN, or put a [reverse proxy](#https-reverse-proxy)
with https in front.

## Settings

| Option | Environment variable | Default | In the Docker image |
| --- | --- | --- | --- |
| `serve --host` | `HOMEBASE_HOST` | `127.0.0.1` | `0.0.0.0` (Compose decides what is published) |
| `serve --port` | `HOMEBASE_PORT` | `8000` | `8000` |
| `serve --schema` | `HOMEBASE_SCHEMA_PATH` | `schema.yaml` | `/config/schema.yaml` |
| `serve --db` | `HOMEBASE_DB_PATH` | `data/db.json` | `/data/db.json` |
| `--api` | `HOMEBASE_API_URL` | `http://localhost:8000/api` | same |
| | `HOMEBASE_ALLOWED_HOSTS` | not set: any name | not set |
| | `HOMEBASE_LOGIN` | `on` | `on` |
| | `HOMEBASE_PASSWORD` | not set: [`/setup`](#login) | not set |
| `--token` | `HOMEBASE_TOKEN` | not set | not set |

`HOMEBASE_ALLOWED_HOSTS` is a comma-separated list of the names you open
homebase under, without port, for example `homebase.home.arpa,192.168.1.10`.
`localhost` and `127.0.0.1` always work.

## https: reverse proxy

A proxy is optional. It gives you https and a name. [Caddy](https://caddyserver.com)
on the same machine, with homebase left on `127.0.0.1`:

```caddyfile
homebase.home.arpa {
    tls internal
    reverse_proxy 127.0.0.1:8000
}
```

`tls internal` uses Caddy's own certificate authority; your devices warn until
you trust it.

homebase believes a proxy's `X-Forwarded-Proto` (the login cookie is then
"Secure") and `X-Forwarded-For` (wrong passwords are counted per client) only
from `127.0.0.1`. If the proxy connects from another address, for example to a
Docker container, name it in `FORWARDED_ALLOW_IPS`. Never use `*` if anybody can
reach homebase without the proxy.

The proxy must pass the original `Host` header on, or homebase refuses changes
as coming from another website. Caddy does; in nginx add
`proxy_set_header Host $http_host;`, and
`proxy_set_header X-Forwarded-Proto $scheme;`. nginx also needs
`client_max_body_size 10m;` for photos.

With `HOMEBASE_LOGIN=off`, or before the password is set, one gap remains: *DNS
rebinding*, where a hostile website points its own domain at your homebase.
`HOMEBASE_ALLOWED_HOSTS` limits the names homebase answers to.

### Other machines

For the command line and [Docker hosts running the collector](collector.md),
publish homebase on your home or private network:

```yaml
ports:
  - "127.0.0.1:8000:8000"
  - "100.64.0.1:8000:8000" # this machine's VPN address (Tailscale, WireGuard)
```

With pip: `homebase serve --host 100.64.0.1`.

## Changing the schema

The Settings page writes `schema.yaml` if the server may write the file.

| To | pip | Docker Compose |
| --- | --- | --- |
| Allow editing in the browser | `chmod u+w schema.yaml`; the file must belong to the user who runs homebase | The schema line under `volumes:` has no `:ro`, and user 1000 can write the file |
| Turn it off | `chmod a-w schema.yaml` | Add `:ro` to the schema line: `./schema.yaml:/config/schema.yaml:ro` |

With Compose, run `docker compose up -d` after changing `docker-compose.yaml`.

- **Existing installations:** older versions of `docker-compose.yaml` mount the
  schema with `:ro`. If yours still does, remove it. Until then the Settings page
  says "schema.yaml is read-only" and its controls are disabled.
- If your user is not user 1000, give the container's group the file:
  `sudo chgrp 1000 schema.yaml && sudo chmod g+w schema.yaml`.
- Checkpoints work with a read-only schema. A restore then brings back the
  database only.

## Checkpoints

A checkpoint is a copy of the database and the schema that you can go back to,
on the page Settings, "Checkpoints".

**Checkpoints are on the same disk as your data. They do not replace a
[backup](#backups).**

- **Where:** in `checkpoints/` next to the database: `data/checkpoints`, or
  `/data/checkpoints` in Docker.
- **What:** one folder each, with `db.json` (records, documents, recently deleted,
  changelog, start page), `schema.yaml` and `info.json` (time, reason, name). The
  folder name starts with date and time. Times are the server's; in Docker that
  is UTC.
- **When:** before the first change of a day (a collector sync counts), before
  every schema change made on the Settings page, before every restore, and when
  you choose "New checkpoint". An automatic one is not made if nothing changed
  since the newest checkpoint. If none can be made before a schema change or a
  restore, that step is refused.
- **How many:** the newest 30 daily ones, and the newest 30 made before schema
  changes and restores. Those you make yourself stay until you delete them. Each
  is a full copy of the database.

"Restore" puts database and schema back together, at once. The state before is
kept as a checkpoint, and the page offers "Undo". The next collector sync brings
collected fields up to date again.

"Delete for good" does not reach into checkpoints. To remove something from them
too, delete it for good first, then delete on the "Checkpoints" page every
checkpoint made before that, including today's.

### Restoring by hand

If the server does not start, copy the files of a checkpoint back. Keep the
present ones until it works. Replace `ID` with the name of a folder.

```bash
# pip: stop homebase, then
ls data/checkpoints
cp data/db.json db.json.before
cp schema.yaml schema.yaml.before
cp data/checkpoints/ID/db.json data/db.json
cp data/checkpoints/ID/schema.yaml schema.yaml
```

Then start homebase again.

```bash
# Compose
docker compose stop
docker compose run --rm -T homebase ls /data/checkpoints
docker compose cp homebase:/data/db.json db.json.before
cp schema.yaml schema.yaml.before
docker compose run --rm -T homebase cat /data/checkpoints/ID/schema.yaml > schema.yaml
docker compose run --rm -T homebase cp /data/checkpoints/ID/db.json /data/db.json
docker compose start
```

## Backups

Three things: the database, the folder `files/` next to it (your photos) and
your `schema.yaml`. All can be copied while homebase is running. Also copy
`auth.json` next to the database if you want to keep passwords and tokens;
without it you choose a new password at `/setup` after a restore. Checkpoints do
not copy photos; they never change, so a backup only ever has to add the new
ones. Photos that no text shows any more stay in the folder.

```bash
# pip
cp -r data/db.json data/files data/auth.json schema.yaml /path/to/backups/

# Compose
docker compose cp homebase:/data/db.json /path/to/backups/db.json
docker compose cp homebase:/data/files /path/to/backups/
docker compose cp homebase:/data/auth.json /path/to/backups/
cp schema.yaml /path/to/backups/
```

`files/` appears with the first photo; before that, leave it out. To restore
with pip, stop homebase, copy `db.json` and `files/` back to `data/` and start
it again. With Compose:

```bash
docker compose stop
docker compose run --rm -T homebase sh -c 'cat > /data/db.json' < /path/to/backups/db.json
docker compose cp /path/to/backups/files homebase:/data/
docker compose start
```

Deleted records and documents stay in the database, and so in its backups, for
30 days (longer if nothing else is deleted after that). "Delete for good" on the
page "Recently deleted" removes them from the database at once;
[checkpoints](#checkpoints) and copies made earlier still contain them.

## A PDF of the handbook, every week

**A PDF that only exists on this server is lost together with the server.** It
is meant for the day the server is off or nobody knows how to start it. Write it
into a folder that is copied elsewhere (Syncthing, Nextcloud, another person's cloud
storage), and print it from time to time.

`homebase export FILE` asks the running server for the handbook and saves it on
the machine where you run the command. If it does not get the complete file, it
exits with an error and the old file stays as it is.

`/etc/systemd/system/homebase-export.service` (change `User`, the path to
`homebase` and the target folder):

```ini
[Unit]
Description=Export the homebase handbook as PDF

[Service]
Type=oneshot
User=alex
# A token with scope full, see "Tokens for collectors and cron"
EnvironmentFile=/etc/homebase-token
ExecStart=/home/alex/homebase/bin/homebase export /home/alex/Sync/handbook.pdf
# After a reboot this may run before homebase is up: try again.
Restart=on-failure
RestartSec=5min
```

`/etc/systemd/system/homebase-export.timer`:

```ini
[Unit]
Description=Weekly homebase handbook export

[Timer]
OnCalendar=weekly
# Catch up after the machine was off.
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now homebase-export.timer
sudo systemctl start homebase-export.service   # try it once
journalctl -u homebase-export.service          # see what happened
```

Or with cron (`crontab -e`), Mondays at 06:00:

```cron
0 6 * * 1 . /home/alex/.homebase-token; export HOMEBASE_TOKEN; /home/alex/homebase/bin/homebase export /home/alex/Sync/handbook.pdf >/dev/null
```

`/home/alex/.homebase-token` holds the line `HOMEBASE_TOKEN=hb_...`, mode 0600.

### With Compose

Give the container the target folder. It must be writable by user 1000. Add to
`volumes:` in `docker-compose.yaml`, then `docker compose up -d`:

```yaml
- /home/alex/Sync:/export
```

In the service file, use these lines instead of `User` and `ExecStart` (with the
folder that holds `docker-compose.yaml`):

```ini
WorkingDirectory=/opt/homelab-docs
EnvironmentFile=/etc/homebase-token
ExecStart=/usr/bin/docker compose exec -T -e HOMEBASE_TOKEN homebase homebase export /export/handbook.pdf
```

The cron line becomes:

```cron
0 6 * * 1 . /home/alex/.homebase-token; export HOMEBASE_TOKEN; cd /opt/homelab-docs && docker compose exec -T -e HOMEBASE_TOKEN homebase homebase export /export/handbook.pdf >/dev/null
```
