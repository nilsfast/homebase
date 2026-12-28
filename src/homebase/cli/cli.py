import argparse
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from typing import NoReturn
from urllib.parse import quote, urlencode, urlsplit

from homebase.core.schema import parse_text
from rich.console import Console
from rich.table import Table
from rich.text import Text

_console = Console()
_err = Console(stderr=True)

_DEFAULT_HOST = os.environ.get("HOMEBASE_HOST", "127.0.0.1")
_DEFAULT_PORT = int(os.environ.get("HOMEBASE_PORT", "8000"))
_DEFAULT_DB = os.environ.get("HOMEBASE_DB_PATH", "data/db.json")
_DEFAULT_API_URL = os.environ.get(
    "HOMEBASE_API_URL", f"http://localhost:{_DEFAULT_PORT}/api"
)

_STATIC_COMMANDS = {
    "serve",
    "schema",
    "sync",
    "export",
    "note",
    "timeline",
    "password",
}
_token = ""  # sent as a header, never printed
# Query parameters of the list endpoint that are not field filters
_PAGING_PARAMS = ("q", "limit", "offset")
_OUTPUT_FORMATS = ("wide", "json", "yaml", "name")


#  Helpers


def _age(ts: float) -> str:
    delta = int(time.time() - ts)
    if delta < 60:
        return f"{delta}s"
    if delta < 3600:
        return f"{delta // 60}m"
    if delta < 86400:
        return f"{delta // 3600}h"
    return f"{delta // 86400}d"


def _field_label(key: str, fields_def: dict) -> str:
    return fields_def.get(key, {}).get("label", key.replace("_", " ").title()).upper()


# Names and messages come from containers and the server: no terminal commands.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _safe(value: object) -> str:
    return _CONTROL.sub("", str(value))


def _die(message: str) -> NoReturn:
    _err.print(Text.assemble(("error: ", "red"), _safe(message)), soft_wrap=True)
    sys.exit(1)


def _text(value: object) -> str:
    """A stored value as people read it in a table."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    if isinstance(value, dict):
        return _safe(json.dumps(value, ensure_ascii=False))
    return _safe(value).removeprefix("homebase://")


def _print_data(data: object, output: str) -> None:
    """Exact JSON/YAML: never wrapped or read as markup."""
    # Escapes keep the data exact where the output cannot take every character.
    utf = sys.stdout.encoding.lower().startswith("utf")
    if output == "yaml":
        import yaml

        sys.stdout.write(yaml.dump(data, sort_keys=False, allow_unicode=utf))
    elif _console.is_terminal:
        _console.print_json(json.dumps(data))
    else:
        sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=not utf) + "\n")


# HTTP


def _fetch_schema(api_url: str) -> dict:
    return _api_request("GET", f"{api_url.rstrip('/')}/schema")


def _error_detail(body: str) -> str:
    try:
        detail = json.loads(body)["detail"]
    except ValueError, KeyError, TypeError:
        if body.lstrip().startswith("<"):  # a web page: keep only its words
            body = re.sub(r"(?is)<(style|script)\b.*?</\1>|<[^>]*>", " ", body)
            body = " ".join(body.split())
        return body.strip()[:1000]
    if isinstance(detail, dict):
        return "; ".join(f"{field}: {reason}" for field, reason in detail.items())
    if isinstance(detail, list):  # FastAPI's own request validation
        return "; ".join(f"{d['loc'][-1]}: {d['msg']}" for d in detail)
    return str(detail)


_HOW_TO_LOG_IN = "Set HOMEBASE_TOKEN to a token from Settings, Tokens."


def _request(
    method: str, url: str, body: dict | None = None, timeout: float = 30
) -> bytes:
    import http.client
    import urllib.error
    import urllib.request

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            old, new = urlsplit(req.full_url), urlsplit(newurl)
            if new.path.endswith(("/login", "/setup")):  # never save that page
                _die(f"{req.full_url} asks for a login. {_HOW_TO_LOG_IN}")
            # urllib would turn a POST into a GET, drop the data and "succeed".
            if req.get_method() != "GET":
                _die(
                    f"{req.full_url} redirects to {newurl}; nothing was sent. "
                    "Put the final address in --api."
                )
            follow = super().redirect_request(req, fp, code, msg, headers, newurl)
            # The token only goes where it was meant to go (or there by https).
            same = new.netloc == old.netloc and new.scheme in (old.scheme, "https")
            if follow and same and _token:
                follow.add_unredirected_header("Authorization", f"Bearer {_token}")
            return follow

    opener = urllib.request.build_opener(Redirect)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    try:
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        if _token:  # "unredirected": urllib must not copy it to another host
            req.add_unredirected_header("Authorization", f"Bearer {_token}")
        with opener.open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            refused = "the token was not accepted (wrong or revoked)"
            _die(f"HTTP 401: {refused if _token else _HOW_TO_LOG_IN}")
        if e.code == 403 and _token:
            _die("HTTP 403: this token may not do that (a sync token only syncs)")
        _die(f"HTTP {e.code}: {_error_detail(e.read().decode(errors='replace'))}")
    except (OSError, ValueError, http.client.HTTPException) as e:
        _die(f"cannot reach {url}: {getattr(e, 'reason', e)}")


def _api_request(method: str, url: str, body: dict | None = None) -> dict:
    raw = _request(method, url, body)
    try:
        result = json.loads(raw)
    except ValueError:
        result = None
    if not isinstance(result, dict):
        _die(f"{url} did not answer with JSON from homebase; is --api correct?")
    return result


_FIELD_METAVAR: dict[str, str] = {
    "string": "TEXT",
    "markdown": "TEXT",
    "url": "URL",
    "email": "EMAIL",
    "date": "YYYY-MM-DD",
    "datetime": "DATETIME",
    "number": "NUMBER",
    "boolean": "true|false",
    "tags": "TAG,TAG",
    "json": "JSON",
    "list": "ITEM,ITEM",
    "relation": "ID",
}


# Rendering


def _kubectl_table(**kwargs) -> Table:
    return Table(
        box=None,
        show_edge=False,
        pad_edge=False,
        header_style="bold",
        padding=(0, 2, 0, 0),
        **kwargs,
    )


def _render_list(items: list[dict], entity_def: dict, output: str | None) -> None:
    if output in ("json", "yaml"):
        _print_data(items, output)
        return

    if not items:
        if output != "name":
            _console.print("[dim]No resources found.[/dim]")
        return

    display_field = entity_def.get("display_field", "name")

    if output == "name":
        for item in items:
            print(_text(item.get(display_field, item.get("id"))))
        return

    fields_def: dict = entity_def.get("fields", {})
    wide = output == "wide"

    # Records leave empty fields out, so no single record has all the columns.
    keys = dict.fromkeys(k for item in items for k in item)
    cols = [k for k in keys if not k.startswith("_") and k != "id"]
    if not wide:
        cols = entity_def.get("list_columns") or cols[:5]

    table = _kubectl_table()
    table.add_column("ID", style="dim", no_wrap=True)
    for col in cols:
        table.add_column(Text(_field_label(col, fields_def)))
    age = wide and "_created" in keys
    if age:
        table.add_column("AGE", style="dim", no_wrap=True)

    for item in items:
        row = [_text(item.get("id"))]
        row += [_text(item.get(c)) for c in cols]
        if age:
            row.append(_age(item["_created"]) if "_created" in item else "")
        table.add_row(*map(Text, row))

    # Wide means every column in full, not squeezed into the terminal.
    (Console(width=10_000) if wide else _console).print(table)


def _render_detail(item: dict, entity_def: dict, output: str | None) -> None:
    if output in ("json", "yaml"):
        _print_data(item, output)
        return

    if output == "name":
        display_field = entity_def.get("display_field", "name")
        print(_text(item.get(display_field, item.get("id"))))
        return

    wide = output == "wide"
    fields_def: dict = entity_def.get("fields", {})

    table = _kubectl_table(show_header=False)
    table.add_column("KEY", style="bold", no_wrap=True)
    table.add_column("VALUE", overflow="fold")

    for key, val in item.items():
        if key.startswith("_"):
            if not wide:
                continue
            label = key.lstrip("_").upper()
            if key in ("_created", "_updated") and isinstance(val, (int, float)):
                display_val = f"{_age(val)}  ({int(val)})"
            else:
                display_val = _text(val)
        else:
            label = _field_label(key, fields_def)
            display_val = _text(val)
        table.add_row(Text(label), Text(display_val))

    _console.print(table)


# Parser builders


def _output_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "-o",
        "--output",
        metavar="FORMAT",
        choices=_OUTPUT_FORMATS,
        default=None,
        help="Output format: wide | json | yaml | name  (default: table)",
    )


def _add_serve_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("serve", help="Start the homebase web server.")
    p.add_argument("--host", "-H", default=_DEFAULT_HOST, help="Bind host.")
    p.add_argument("--port", "-p", type=int, default=_DEFAULT_PORT, help="Bind port.")
    p.add_argument(
        "--schema",
        "-s",
        type=Path,
        default=os.environ.get("HOMEBASE_SCHEMA_PATH"),
        help="Path to schema.yaml. Without it, ./schema.yaml is used or created.",
    )
    p.add_argument(
        "--db",
        "-d",
        type=Path,
        default=Path(_DEFAULT_DB),
        help="Path to TinyDB JSON file.",
    )
    p.add_argument("--reload", action="store_true", help="Enable hot-reload (dev).")


def _add_schema_parser(sub: argparse._SubParsersAction) -> None:
    sub.add_parser("schema", help="List entity types defined on the remote server.")


def _add_field_option(
    p: argparse.ArgumentParser, name: str, help_text: str, **kw
) -> None:
    """--<field>, stored as args.f_<field> so no field name can shadow ours."""
    flag = name.replace("_", "-")
    kw.update(dest=f"f_{name}", default=None, help=help_text.replace("%", "%%"))
    try:
        p.add_argument(f"--{flag}", **kw)
    except argparse.ArgumentError:  # e.g. a field called "help" or "output"
        p.add_argument(f"--field-{flag}", **kw)


def _build_field_arg(
    p: argparse.ArgumentParser,
    name: str,
    fdef: dict,
    *,
    required: bool = False,
    clearable: bool = False,
) -> None:
    ftype = fdef.get("type", "string")
    label = fdef.get("label", name.replace("_", " ").title())
    kw: dict = {}

    if ftype == "enum":
        opts = fdef.get("options", [])
        if opts:
            # "" clears the field on update
            kw["choices"] = [*opts, ""] if clearable else opts
            kw["metavar"] = "{" + ",".join(map(str, opts)) + "}"
    else:
        kw["metavar"] = _FIELD_METAVAR.get(ftype, "VALUE")
        if ftype == "relation":
            if fdef.get("target") == "*":
                kw["metavar"] = "TYPE/ID"
            if fdef.get("many"):
                kw["metavar"] = f"{kw['metavar']},{kw['metavar']}"

    help_text = label
    if required:
        help_text += "  [required]"
        kw["required"] = True

    _add_field_option(p, name, help_text, **kw)


def _typed(value: str, fdef: dict) -> object:
    """Command-line text as the value the field's type expects."""
    parsed = parse_text(fdef.get("type", "string"), value, many=fdef.get("many", False))
    if fdef.get("target") != "*":
        return parsed

    def ref(v: object) -> object:
        if isinstance(v, str) and re.fullmatch(r"[\w-]+/\d+", v):
            return f"homebase://{v}"
        return v

    return [ref(v) for v in parsed] if isinstance(parsed, list) else ref(parsed)


def _body_from_args(
    args: argparse.Namespace, fields: dict, *, clear_empty: bool = False
) -> dict:
    body: dict = {}
    for fname, fdef in fields.items():
        val = getattr(args, f"f_{fname}", None)
        if val is not None:
            body[fname] = None if clear_empty and val == "" else _typed(val, fdef)
    return body


def _where(text: str) -> tuple[str, str]:
    field, sep, value = text.partition("=")
    if not sep or not field or field in _PAGING_PARAMS:
        raise argparse.ArgumentTypeError(f"expected FIELD=VALUE, got {text!r}")
    return field, value


def _add_entity_parsers(sub: argparse._SubParsersAction, schema_data: dict) -> None:
    for etype, entity_def in schema_data.get("entities", {}).items():
        if etype in _STATIC_COMMANDS:  # built-in commands win
            continue
        ep = sub.add_parser(etype, help=f"Manage {etype} records.")
        esub = ep.add_subparsers(dest="action", metavar="ACTION")
        esub.required = True

        fields: dict = entity_def.get("fields", {})
        display_field: str = entity_def.get("display_field", "name")
        display_fdef: dict = fields.get(display_field, {})
        display_label: str = display_fdef.get(
            "label", display_field.replace("_", " ").title()
        )

        # list
        lp = esub.add_parser("list", help=f"List {etype} records.")
        lp.add_argument("--q", metavar="TEXT", help="Search query.")
        lp.add_argument(
            "--limit", type=int, default=20, help="Max results (default: 20)."
        )
        lp.add_argument("--offset", type=int, default=0, help="Result offset.")
        lp.add_argument(
            "--where",
            action="append",
            type=_where,
            default=[],
            metavar="FIELD=VALUE",
            help="Filter by any field. Repeatable.",
        )
        _output_arg(lp)
        for fname, fdef in fields.items():
            ftype = fdef.get("type")
            if ftype not in ("enum", "boolean") or fname in _PAGING_PARAMS:
                continue
            opts = fdef.get("options") if ftype == "enum" else ["true", "false"]
            _add_field_option(
                lp, fname, f"Filter by {fdef.get('label', fname)}.", choices=opts
            )

        # get
        gp = esub.add_parser("get", help=f"Fetch a {etype} record by ID.")
        gp.add_argument("id", type=int, help="Record ID.")
        _output_arg(gp)

        # create — display_field is positional; remaining fields are --flags
        cp = esub.add_parser("create", help=f"Create a {etype} record.")
        cp.add_argument(
            f"f_{display_field}",
            metavar=display_field.upper(),
            help=display_label.replace("%", "%%"),
            # The server names an assessment and dates it today.
            nargs="?" if entity_def.get("assessment") else None,
        )
        for fname, fdef in fields.items():
            if fname == display_field:
                continue
            needed = fdef.get("required", False) and "default" not in fdef
            needed = needed and fname != (entity_def.get("assessment") or {}).get(
                "date"
            )
            _build_field_arg(cp, fname, fdef, required=needed)

        # update — all fields optional --flags; id is positional
        up = esub.add_parser("update", help=f"Update a {etype} record.")
        up.add_argument("id", type=int, help="Record ID.")
        for fname, fdef in fields.items():
            _build_field_arg(up, fname, fdef, clearable=True)

        # delete
        dp = esub.add_parser("delete", help=f"Delete a {etype} record.")
        dp.add_argument("id", type=int, help="Record ID.")


#  Command handlers


def _create_schema(path: Path) -> None:
    """Put the example schema where there is none yet. Never overwrites."""
    example = (Path(__file__).parents[1] / "example-schema.yaml").read_bytes()
    try:
        with path.open("xb") as f:
            f.write(example)
    except FileExistsError:
        return
    except OSError as e:
        _die(
            f"cannot create {path.resolve()}: {e.strerror}. "
            "Start in a writable folder or pass --schema."
        )
    print(f"Created {path.resolve()} from the example schema.", flush=True)


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    if args.schema is None:  # a path that was asked for is never created
        args.schema = Path("schema.yaml")
        _create_schema(args.schema)
    os.environ["HOMEBASE_SCHEMA_PATH"] = str(args.schema)
    os.environ["HOMEBASE_DB_PATH"] = str(args.db)
    os.environ["HOMEBASE_HOST"] = args.host
    os.environ["HOMEBASE_PORT"] = str(args.port)
    import homebase.server.api  # noqa: F401  (a broken schema stops here)

    _console.print(
        f"[bold]homebase[/bold] serving on "
        f"[cyan]http://{args.host}:{args.port}[/cyan]  "
        f"(schema: [dim]{args.schema}[/dim])"
    )
    uvicorn.run(
        "homebase.server.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


def cmd_schema(schema_data: dict) -> None:
    entities = schema_data.get("entities", {})
    if not entities:
        _console.print("[dim]No entity types defined.[/dim]")
        return

    table = _kubectl_table()
    table.add_column("NAME")
    table.add_column("LABEL")
    table.add_column("PLURAL")
    table.add_column("FIELDS", style="dim")

    for name, edef in entities.items():
        table.add_row(
            Text(_safe(name)),
            Text(_safe(edef.get("label", name))),
            Text(_safe(edef.get("plural", ""))),
            str(len(edef.get("fields", {}))),
        )

    _console.print(table)


def cmd_entity(api_url: str, schema_data: dict, args: argparse.Namespace) -> None:
    entity_type: str = args.command
    action: str = args.action
    entity_def: dict = schema_data.get("entities", {}).get(entity_type, {})
    base = f"{api_url.rstrip('/')}/inventory/{quote(entity_type)}"

    if action == "list":
        params: list[tuple[str, object]] = []
        if args.q:
            params.append(("q", args.q))
        if args.limit != 20:
            params.append(("limit", args.limit))
        if args.offset:
            params.append(("offset", args.offset))
        for fname in entity_def.get("fields", {}):
            value = getattr(args, f"f_{fname}", None)
            if value is not None:
                params.append((fname, value))
        params += args.where
        qs = "?" + urlencode(params) if params else ""
        result = _api_request("GET", f"{base}{qs}")
        items: list[dict] = result.get("items", [])
        total: int = result.get("total", len(items))
        _render_list(items, entity_def, args.output)
        if items and args.output not in ("json", "yaml", "name"):
            shown = len(items)
            suffix = f"{shown}/{total}" if shown < total else str(total)
            _console.print(f"[dim]{suffix}[/dim]")

    elif action == "get":
        result = _api_request("GET", f"{base}/{args.id}")
        _render_detail(result, entity_def, args.output)

    elif action == "create":
        body = _body_from_args(args, entity_def.get("fields", {}))
        result = _api_request("POST", base, body)
        _console.print(f"{entity_type}/{result.get('id')} created")

    elif action == "update":
        result = _api_request(
            "PUT",
            f"{base}/{args.id}",
            _body_from_args(args, entity_def.get("fields", {}), clear_empty=True),
        )
        _console.print(f"{entity_type}/{result.get('id')} updated")

    elif action == "delete":
        result = _api_request("DELETE", f"{base}/{args.id}")
        _console.print(f"{entity_type}/{result.get('deleted')} deleted")


def cmd_export(args: argparse.Namespace) -> None:
    api = args.api.rstrip("/")
    server = api.removesuffix("/api")
    path: Path = args.file
    target = path.resolve()  # keep a symlinked file a symlink
    if target.is_dir():
        _die(f"{path} is a folder; give a file name such as handbook.pdf")
    data = _request(
        "GET",
        server + ("/handbook/print" if args.html else "/handbook.pdf"),
        timeout=300,
    )
    if args.html:
        complete = b"</html>" in data.lower()
    else:
        complete = data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
    if not complete:
        kind = "an HTML page" if args.html else "a PDF"
        _die(f"the server did not send {kind} completely; {path} was not changed")

    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        try:
            with open(tmp, "wb") as f:
                if target.exists():  # a private or shared file stays that way
                    os.fchmod(f.fileno(), target.stat().st_mode)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError as e:
        _die(f"cannot write {path}: {e.strerror}")

    try:
        _api_request("POST", f"{api}/export/recorded")
    except SystemExit:
        _die(f"{path} was written, but the server could not record the export")
    _console.print(Text(f"exported {path}"), soft_wrap=True)


def cmd_sync(args: argparse.Namespace) -> None:
    from homebase.collector import CollectorError, collect_docker

    try:
        items = collect_docker()
    except CollectorError as e:
        _die(f"{e} (nothing was sent)")

    payload = {"host": args.host_name, "items": items}
    if args.dry_run:
        _print_data(payload, "json")
        return

    url = f"{args.api.rstrip('/')}/sync/{args.source}"
    result = _api_request("POST", url, payload)
    _console.print(
        Text(
            f"synced {args.source} on {args.host_name}: {result.get('created', 0)} "
            f"created, {result.get('updated', 0)} updated, "
            f"{result.get('missing', 0)} missing"
        ),
        soft_wrap=True,
    )
    for warning in result.get("warnings", []):
        _err.print(Text(f"warning: {_safe(warning)}"), soft_wrap=True)


def _add_sync_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("sync", help="Send what is running here to the server.")
    ssub = p.add_subparsers(dest="source", metavar="SOURCE", required=True)
    dp = ssub.add_parser("docker", help="Docker containers on this machine.")
    dp.add_argument(
        "--host-name",
        metavar="NAME",
        default=socket.gethostname().split(".")[0],
        help="Name of this machine (default: %(default)s).",
    )
    dp.add_argument(
        "--dry-run", action="store_true", help="Print what would be sent; send nothing."
    )


def _add_export_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("export", help="Save the handbook to a file.")
    p.add_argument("file", type=Path, metavar="FILE", help="e.g. handbook.pdf")
    p.add_argument(
        "--html", action="store_true", help="Save the printable web page instead."
    )


def cmd_password(args: argparse.Namespace) -> None:
    from getpass import getpass

    from homebase.server.auth import Damaged, Store, password_problem, verify

    db: Path = args.db
    if not db.is_file():
        _die(f"there is no database at {db}; give its path with --db")
    store = Store(db.parent / "auth.json")
    try:
        reader = store.read()["reader"]
        password = getpass("New owner password: ")
        if problem := password_problem(password):
            _die(problem)
        if getpass("Again: ") != password:
            _die("the two passwords are not the same")
        if reader and verify(password, reader):
            _die("that is the reader password; choose another one")
        store.reset_password(password)
        if hasattr(os, "geteuid") and os.geteuid() == 0:  # the server must read it
            owner = db.stat()
            os.chown(store.path, owner.st_uid, owner.st_gid)
    except Damaged as e:
        _die(str(e))
    except OSError as e:
        _die(f"cannot write {store.path}: {e.strerror}")
    _console.print("Password changed. All owner logins have ended; tokens still work.")


def cmd_note(args: argparse.Namespace) -> None:
    body = {"text": args.text, "record": args.record}
    result = _api_request("POST", f"{args.api.rstrip('/')}/note", body)
    about = f"on {result['record']}" if result.get("record") else "without a record"
    _console.print(Text(f"note added {_safe(about)}"), soft_wrap=True)


def cmd_timeline(args: argparse.Namespace) -> None:
    query: dict[str, object] = {"limit": args.limit}
    if args.record is not None:
        query["record"] = args.record
    url = f"{args.api.rstrip('/')}/timeline?{urlencode(query)}"
    for row in _api_request("GET", url).get("items", []):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["at"]))
        details = [
            ", ".join(r["name"] for r in row["records"]),
            row["text"],
            *row["changes"],
            f"({row['on']})" if row["on"] else "",
        ]
        line = "  ".join([when, row["title"], *filter(None, details)])
        _console.print(Text(_safe(line)), soft_wrap=True)


def _add_timeline_parsers(sub: argparse._SubParsersAction) -> None:
    about = 'Title of a record, or e.g. "host/1".'
    p = sub.add_parser("note", help="Write down what you changed.")
    p.add_argument("record", nargs="?", metavar="RECORD", help=about + " Optional.")
    p.add_argument("text", metavar="TEXT", help="The note, in quotes.")
    p = sub.add_parser("timeline", help="Show what changed, newest first.")
    p.add_argument("record", nargs="?", metavar="RECORD", help=about + " Optional.")
    p.add_argument("--limit", type=int, default=20, help="Entries (default: 20).")


# Entry point


def _take_token() -> str:
    """--token anywhere on the line, else HOMEBASE_TOKEN. Taken out of argv, so
    that no message of argparse can repeat it."""
    token = os.environ.get("HOMEBASE_TOKEN", "")
    rest = sys.argv[1:]
    i = 0
    while i < len(rest) and rest[i] != "--":
        if rest[i] == "--token" and i + 1 < len(rest):
            token = rest[i + 1]
            del rest[i : i + 2]
        elif rest[i].startswith("--token="):
            token = rest.pop(i).removeprefix("--token=")
        else:
            i += 1
    sys.argv[1:] = rest
    token = token.strip()
    if not all("!" <= c <= "~" for c in token):
        _die("the token is not valid (it has spaces or unusual characters)")
    return token


def _peek_argv() -> tuple[str, str | None]:
    """Scan sys.argv to extract --api value and first positional without full parsing."""
    argv = sys.argv[1:]
    api_url = _DEFAULT_API_URL
    first_pos: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if first_pos is not None:
            break
        if arg == "--api" and i + 1 < len(argv):
            api_url = argv[i + 1]
            i += 2
        elif arg.startswith("--api="):
            api_url = arg[6:]
            i += 1
        elif not arg.startswith("-") and first_pos is None:
            first_pos = arg
            i += 1
        else:
            i += 1
    return api_url, first_pos


def main() -> None:
    # A terminal that cannot show a character gets "?" instead of a crash.
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        _run()
        sys.stdout.flush()
    except BrokenPipeError:  # e.g. `| head -1`
        # Nothing is left to write to, also not when Python flushes on exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)


def _run() -> None:
    global _token
    _token = _take_token()
    api_url, first_pos = _peek_argv()

    parser = argparse.ArgumentParser(
        prog="homebase",
        description="Homebase: homelab documentation and inventory tool.",
        allow_abbrev=False,  # "--tok x" must not be a second way to give the token
    )
    parser.add_argument(
        "--token",
        metavar="TOKEN",
        help="Token from Settings, Tokens. Better set HOMEBASE_TOKEN: other users "
        "of this machine can see the command line.",
    )
    parser.add_argument(
        "--api",
        default=api_url,
        metavar="URL",
        help=f"Base API URL (default: {_DEFAULT_API_URL!r}, env: HOMEBASE_API_URL).",
    )

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    _add_serve_parser(sub)
    _add_schema_parser(sub)
    _add_sync_parser(sub)
    _add_export_parser(sub)
    _add_timeline_parsers(sub)
    p = sub.add_parser("password", help="Set a new owner password on this machine.")
    p.add_argument(
        "--db",
        type=Path,
        default=Path(_DEFAULT_DB),
        metavar="FILE",
        help="The database; auth.json is next to it (default: %(default)s).",
    )

    schema_data: dict = {}

    # Only fetch remote schema when the command is (or could be) an entity type.
    if first_pos is not None and first_pos not in _STATIC_COMMANDS:
        schema_data = _fetch_schema(api_url)
        _add_entity_parsers(sub, schema_data)

    args = parser.parse_args()

    if args.command == "serve":
        cmd_serve(args)
    elif args.command == "schema":
        if not schema_data:
            schema_data = _fetch_schema(args.api)
        cmd_schema(schema_data)
    elif args.command == "sync":
        cmd_sync(args)
    elif args.command == "export":
        cmd_export(args)
    elif args.command == "password":
        cmd_password(args)
    elif args.command == "note":
        cmd_note(args)
    elif args.command == "timeline":
        cmd_timeline(args)
    else:
        cmd_entity(args.api, schema_data, args)
