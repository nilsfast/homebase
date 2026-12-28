# Running homebase

**homebase has no login.** Whoever can reach it can read, change and delete
everything. That includes the schema and the checkpoints: they can change your
record types, restore an earlier state and delete checkpoints. Out of the box it
is only reachable from the machine it runs on.
Keep it that way, or put a login or a private network (VPN) in front of it.
Never expose it to the internet.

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
- Command line: `docker compose exec homebase homebase schema`.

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

## Settings

| Option | Environment variable | Default | In the Docker image |
| --- | --- | --- | --- |
| `serve --host` | `HOMEBASE_HOST` | `127.0.0.1` | `0.0.0.0` (Compose decides what is published) |
| `serve --port` | `HOMEBASE_PORT` | `8000` | `8000` |
| `serve --schema` | `HOMEBASE_SCHEMA_PATH` | `schema.yaml` | `/config/schema.yaml` |
| `serve --db` | `HOMEBASE_DB_PATH` | `data/db.json` | `/data/db.json` |
| `--api` | `HOMEBASE_API_URL` | `http://localhost:8000/api` | same |
| | `HOMEBASE_ALLOWED_HOSTS` | not set: any name | not set |

`HOMEBASE_ALLOWED_HOSTS` is a comma-separated list of the names you open
homebase under, without port, for example `homebase.home.arpa,192.168.1.10`.
`localhost` and `127.0.0.1` always work.

## A login in front: reverse proxy

[Caddy](https://caddyserver.com) on the same machine, with homebase left on
`127.0.0.1`. Create the password hash with `caddy hash-password`.

```caddyfile
homebase.home.arpa {
    tls internal
    basic_auth {
        alex PASTE_THE_HASH_HERE
    }
    reverse_proxy 127.0.0.1:8000
}
```

`tls internal` uses Caddy's own certificate authority; your devices warn until
you trust it.

homebase refuses changes that a browser sends from another website. For that,
the proxy must pass the original `Host` header on. Caddy does; in nginx add
`proxy_set_header Host $http_host;`. nginx also needs
`client_max_body_size 10m;` for photos.

A remaining gap is *DNS rebinding*: a hostile website points its own domain at
your homebase and then looks like the same site to your browser. A proxy that
only answers to its own name stops this. Without a proxy, set
`HOMEBASE_ALLOWED_HOSTS`.

### Other machines and the command line

The `homebase` command **cannot log in**: it has no option for a user name or
password, so `sync`, `export` and the other commands do not get through
`basic_auth`. Either:

- run them on the homebase machine, where `http://localhost:8000/api` skips the
  proxy, or
- for other machines, such as [Docker hosts running the collector](collector.md),
  publish homebase on a private network only and use that address:

  ```yaml
  ports:
    - "127.0.0.1:8000:8000"
    - "100.64.0.1:8000:8000" # this machine's VPN address (Tailscale, WireGuard)
  ```

  With pip: `homebase serve --host 100.64.0.1`. Everyone on that network then
  has full access without a password, so keep it to your own machines.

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
your `schema.yaml`. All can be copied while homebase is running. Checkpoints do
not copy photos; they never change, so a backup only ever has to add the new
ones. Photos that no text shows any more stay in the folder.

```bash
# pip
cp -r data/db.json data/files schema.yaml /path/to/backups/

# Compose
docker compose cp homebase:/data/db.json /path/to/backups/db.json
docker compose cp homebase:/data/files /path/to/backups/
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
0 6 * * 1 /home/alex/homebase/bin/homebase export /home/alex/Sync/handbook.pdf >/dev/null
```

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
ExecStart=/usr/bin/docker compose exec -T homebase homebase export /export/handbook.pdf
```

The cron line becomes:

```cron
0 6 * * 1 cd /opt/homelab-docs && docker compose exec -T homebase homebase export /export/handbook.pdf >/dev/null
```
