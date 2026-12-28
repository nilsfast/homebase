"""The login: passwords, sessions and tokens, and who may ask for what.

Everything is refused unless this module allows it. Passwords, sessions and tokens
live in auth.json next to the database, as hashes only. It is not part of the
database, so no checkpoint, restore or export touches it.

Importing this must not open the database: `homebase password` uses it too.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from homebase.core.db import replace_file

COOKIE = "homebase_session"
SESSION_SECONDS = 30 * 24 * 3600
DAY = 24 * 3600
MIN_PASSWORD, MAX_PASSWORD = 10, 1000
MAX_FORM = 10_000  # bytes: what /login and /setup take from a stranger
SCOPES = ("sync", "full")
SCRYPT = (2**15, 8, 3)  # n, r, p: 32 MB, about 0.2 s
_hashing = threading.BoundedSemaphore(2)
_log = logging.getLogger(__name__)


class Damaged(Exception):
    """auth.json cannot be read. Nothing is allowed until the owner fixes it."""


# --- Passwords ---


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _hashing:  # each one takes memory: never many at once
        return hashlib.scrypt(
            password.encode(errors="replace"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=64 * 1024 * 1024,
        )


def hash_password(password: str) -> str:
    n, r, p = SCRYPT
    salt = secrets.token_bytes(16)
    return f"scrypt${n}${r}${p}${salt.hex()}${_scrypt(password, salt, n, r, p).hex()}"


def verify(password: str, stored: str | None) -> bool:
    """False also without a stored hash, after the same work."""
    try:
        _, n, r, p, salt, digest = (stored or "").split("$")
        found = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
        return hmac.compare_digest(found, bytes.fromhex(digest))
    except ValueError:
        _scrypt(password, b"no password here", *SCRYPT)
        return False


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"At least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"At most {MAX_PASSWORD} characters."
    return None


def _digest(secret: str) -> str:
    """For session ids and tokens: they are random, so a fast hash is enough."""
    return hashlib.sha256(secret.encode(errors="replace")).hexdigest()


# --- The file ---


def _empty() -> dict:
    return {"owner": None, "reader": None, "sessions": {}, "tokens": {}}


def _valid(data: object) -> bool:
    if not isinstance(data, dict) or data.keys() != _empty().keys():
        return False
    if not all(isinstance(data[k], str | None) for k in ("owner", "reader")):
        return False
    sessions, tokens = data["sessions"], data["tokens"]
    if not isinstance(sessions, dict) or not isinstance(tokens, dict):
        return False
    return all(
        isinstance(s, dict)
        and s.get("role") in ("owner", "reader")
        and isinstance(s.get("expires"), int | float)
        and isinstance(s.get("renewed"), int | float)
        for s in sessions.values()
    ) and all(
        isinstance(t, dict)
        and t.get("scope") in SCOPES
        and all(isinstance(t.get(k), str) for k in ("name", "hash"))
        and isinstance(t.get("created"), int | float)
        and isinstance(t.get("used"), int | float | None)
        for t in tokens.values()
    )


class Store:
    """auth.json, read again when it changed on disk."""

    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self._lock = threading.RLock()
        self._stamp: tuple[int, int, int] | None = None
        self._data = _empty()

    def read(self) -> dict:
        """Shared by all readers: change it only through edit()."""
        with self._lock:
            try:
                stat = self.path.stat()
                stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                if stamp != self._stamp:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    if not _valid(data):
                        raise ValueError("unexpected content")
                    self._data, self._stamp = data, stamp
            except FileNotFoundError:
                self._data, self._stamp = _empty(), None
            except (OSError, ValueError, RecursionError) as e:
                raise Damaged(
                    f"{self.path} is damaged or cannot be read. homebase stays locked "
                    "until you repair it, or delete it and choose a new password."
                ) from e
            return self._data

    @contextmanager
    def edit(self) -> Iterator[dict]:
        """Read, change and write in one step. An error inside writes nothing."""
        # ponytail: locks this process only. `homebase password` run in the same
        # millisecond as a write here can be lost; run it again.
        with self._lock:
            data = json.loads(json.dumps(self.read()))
            yield data
            now = time.time()
            data["sessions"] = {
                k: s for k, s in data["sessions"].items() if s["expires"] > now
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # A new file is private from the start (mkstemp).
            replace_file(self.path, json.dumps(data, indent=2))
            self._stamp = None

    def set_first_password(self, password: str) -> bool:
        """False if there is one already, also if another request was quicker."""
        hashed = hash_password(password)
        with self._lock:
            if self.read()["owner"]:
                return False
            with self.edit() as data:
                data["owner"] = hashed
            return True

    def reset_password(self, password: str) -> None:
        """A new owner password without the old one. All owner sessions end."""
        hashed = hash_password(password)
        with self.edit() as data:
            data["owner"] = hashed
            _end_sessions(data, "owner")


def _end_sessions(data: dict, role: str, keep: str | None = None) -> None:
    data["sessions"] = {
        k: s for k, s in data["sessions"].items() if s["role"] != role or k == keep
    }


# --- Set up by server/api.py ---

enabled = True
store: Store


def start(db_path: Path) -> None:
    """Read the settings. A wrong one ends the start with one line."""
    global enabled, store
    switch = os.environ.get("HOMEBASE_LOGIN", "on")
    if switch not in ("on", "off"):
        raise SystemExit("homebase: HOMEBASE_LOGIN must be on or off")
    enabled = switch == "on"
    store = Store(Path(db_path).parent / "auth.json")
    if not enabled:
        print(
            "homebase: WARNING: the login is off (HOMEBASE_LOGIN=off): whoever can "
            "reach homebase can change everything.",
            file=sys.stderr,
            flush=True,
        )
        return
    try:
        if not store.read()["owner"] and (
            password := os.environ.get("HOMEBASE_PASSWORD")
        ):
            if problem := password_problem(password):
                raise SystemExit(f"homebase: HOMEBASE_PASSWORD: {problem}")
            store.set_first_password(password)
    except Damaged as e:
        _log.error("%s", e)


# --- Guessing ---

_WINDOWS = {"client": (5, 300), "all": (30, 60)}  # failures, seconds
_failures: dict[str | None, list[float]] = {}  # None: all clients together
_failures_lock = threading.Lock()


def _attempt(client: str) -> float:
    """Count an attempt as failed before it is checked, or refuse it (429).

    ponytail: in memory, so a restart forgets. Someone with many addresses can keep
    everybody from logging in while they go on, at most a minute longer. Sessions
    and tokens keep working, and so does `homebase password`.
    """
    now = time.monotonic()
    with _failures_lock:
        for key, times in list(_failures.items()):
            seconds = _WINDOWS["all" if key is None else "client"][1]
            _failures[key] = [t for t in times if now - t < seconds]
            if not _failures[key]:
                del _failures[key]
        if (
            len(_failures.get(client, [])) >= _WINDOWS["client"][0]
            or len(_failures.get(None, [])) >= _WINDOWS["all"][0]
        ):
            raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
        _failures.setdefault(client, []).append(now)
        _failures.setdefault(None, []).append(now)
    return now


def _succeeded(client: str, at: float) -> None:
    with _failures_lock:
        _failures.pop(client, None)
        if at in _failures.get(None, []):
            _failures[None].remove(at)


def _client(request: Request) -> str:
    return request.client.host if request.client else ""


# --- Who is asking, and may they ---


def _note(table: str, key: str, values: dict) -> bool:
    """Bookkeeping on a request. A full disk must not stop anybody from reading."""
    try:
        with store.edit() as data:
            if key in data[table]:
                data[table][key] |= values
    except OSError:
        _log.exception("could not write %s", store.path)
        return False
    return True


def _role(request: Request, data: dict) -> str | None:
    """owner or reader (a session), full or sync (a token), or None."""
    now = time.time()
    if header := request.headers.get("authorization"):
        kind, _, value = header.partition(" ")
        if kind.lower() == "bearer":  # a token: the cookie does not count
            found = _digest(value.strip())
            for key, token in data["tokens"].items():
                if hmac.compare_digest(token["hash"], found):
                    if now - (token["used"] or 0) > DAY:
                        _note("tokens", key, {"used": now})
                    return token["scope"]
            return None
    if not (sid := request.cookies.get(COOKIE)):
        return None
    key = _digest(sid)
    session = data["sessions"].get(key)
    if not session or session["expires"] <= now:
        return None
    # A reader session lasts only as long as there is a reader password.
    if not data[session["role"]]:
        return None
    request.state.session = key
    renewal = {"renewed": now, "expires": now + SESSION_SECONDS}
    if now - session["renewed"] > DAY and _note("sessions", key, renewal):
        request.state.renew = sid
    return session["role"]


def _reader_page(path: str) -> bool:
    return path in ("/handbook", "/handbook.pdf") or path.startswith(
        ("/handbook/", "/files/")
    )


def _allowed(role: str | None, method: str, path: str) -> bool:
    if role == "owner":
        return True
    if role == "full":  # a token cannot change passwords or make more tokens
        return not path.startswith(
            ("/settings/login", "/settings/tokens", "/api/access")
        )
    if role == "reader":
        return path == "/logout" or method in ("GET", "HEAD") and _reader_page(path)
    if role == "sync":
        return method == "POST" and path.startswith("/api/sync/")
    return False


def check(request: Request) -> Response | None:
    """The answer for a request that is refused; None to let it through."""
    state = request.state
    state.role, state.session, state.renew = None, None, None
    # scope, not request.url: that one is built from the Host header.
    path = request.scope["path"]
    if not enabled or path.startswith("/static/") or path == "/health":
        return None
    try:
        data = store.read()
        if path in ("/login", "/setup"):
            size = request.headers.get("content-length", "")
            if request.method == "POST" and not (
                size.isdecimal() and int(size) <= MAX_FORM
            ):
                return PlainTextResponse("The request is too large.", 413)
            return None
        state.role = _role(request, data)
    except Damaged as e:
        _log.error("%s", e)
        return PlainTextResponse(str(e), 503)
    if _allowed(state.role, request.method, path):
        return None
    return _refusal(request, state.role, path, has_password=bool(data["owner"]))


def _refusal(
    request: Request, role: str | None, path: str, has_password: bool
) -> Response:
    reading = request.method in ("GET", "HEAD")
    status = 403 if role else 401
    if role == "reader":
        detail, target = "The reader password only opens the handbook.", "/handbook"
    elif role:
        detail, target = "This token may not do that.", None
    elif not has_password:
        detail, target = "No password yet: open /setup.", "/setup"
    else:
        detail = "Not logged in. Log in again in a new tab, then save again."
        target = "/login"

    def with_next(address: str) -> str:
        if target != "/login":
            return target or "/"
        return f"/login?next={quote(safe_next(address))}"

    if target and request.headers.get("hx-request") == "true":
        here = urlsplit(request.headers.get("hx-current-url", ""))
        address = here.path + (f"?{here.query}" if here.query else "")
        return PlainTextResponse(
            detail, status, headers={"HX-Redirect": with_next(address)}
        )
    if path.startswith("/api/"):
        return JSONResponse({"detail": detail}, status)
    if path == "/logout":
        return RedirectResponse("/login", 303)
    # Only a browser is sent on: a script (curl, an old `homebase export`) must not
    # take the login page for what it asked for.
    token = request.headers.get("authorization", "").lower().startswith("bearer ")
    browser = "text/html" in request.headers.get("accept", "") and not token
    if target and reading and browser:
        query = request.scope["query_string"].decode("latin-1")
        return RedirectResponse(with_next(path + (f"?{query}" if query else "")), 303)
    return PlainTextResponse(detail, status)


def safe_next(address: str) -> str:
    """Where to go after the login: a path of this server, or the start page."""
    local = (
        address.startswith("/")
        and not address.startswith("//")
        and "\\" not in address
        and address.isprintable()  # browsers drop tabs and line breaks
    )
    if not local or urlsplit(address).path in ("/login", "/setup", "/logout"):
        return "/"
    return address


def set_cookie(request: Request, response: Response, sid: str) -> None:
    response.set_cookie(
        COOKIE,
        sid,
        max_age=SESSION_SECONDS,
        path="/",
        httponly=True,
        samesite="lax",
        # uvicorn sets the scheme from a proxy it trusts.
        secure=request.url.scheme == "https",
    )


def _log_in(request: Request, role: str, to: str) -> Response:
    sid = secrets.token_urlsafe(32)
    now = time.time()
    with store.edit() as data:
        if old := request.cookies.get(COOKIE):
            data["sessions"].pop(_digest(old), None)
        data["sessions"][_digest(sid)] = {
            "role": role,
            "expires": now + SESSION_SECONDS,
            "renewed": now,
        }
    response = RedirectResponse(to, 303)
    set_cookie(request, response, sid)
    return response


# --- Routes ---

router = APIRouter()


@router.api_route("/health", methods=["GET", "HEAD"])
def health():
    """For the Docker HEALTHCHECK: fails if the database cannot be read."""
    from homebase.core.config import db

    db.counts([])
    return PlainTextResponse("ok")


def _form(
    request: Request,
    setup: bool,
    error: str | None = None,
    next: str = "/",
    status: int = 200,
) -> HTMLResponse:
    from homebase.core.config import templates

    return templates.TemplateResponse(
        request,
        "login.html",
        {"setup": setup, "error": error, "next": next, "min": MIN_PASSWORD},
        status_code=status,
    )


@router.get("/login")
def login_page(request: Request, next: str = "/"):
    if not enabled:
        return RedirectResponse("/", 303)
    if not store.read()["owner"]:
        return RedirectResponse("/setup", 303)
    return _form(request, False, next=safe_next(next))


@router.post("/login")
def log_in(request: Request, password: str = Form(""), next: str = Form("/")):
    if not enabled:
        return RedirectResponse("/", 303)
    data = store.read()
    if not data["owner"]:
        return RedirectResponse("/setup", 303)
    to = safe_next(next)
    try:
        attempt = _attempt(_client(request))
    except HTTPException as e:
        return _form(request, False, e.detail, to, e.status_code)
    password = password[: MAX_PASSWORD + 1]
    # Both are checked every time, so the time does not tell which one exists.
    owner = verify(password, data["owner"])
    reader = verify(password, data["reader"])
    if not owner and not reader:
        return _form(request, False, "Wrong password.", to, 401)
    _succeeded(_client(request), attempt)
    if owner:
        return _log_in(request, "owner", to)
    return _log_in(
        request, "reader", to if _reader_page(urlsplit(to).path) else "/handbook"
    )


@router.get("/setup")
def setup_page(request: Request):
    if not enabled or store.read()["owner"]:
        return RedirectResponse("/login" if enabled else "/", 303)
    return _form(request, True)


@router.post("/setup")
def set_up(request: Request, password: str = Form(""), again: str = Form("")):
    if not enabled:
        return RedirectResponse("/", 303)
    if store.read()["owner"]:
        return PlainTextResponse("There is a password already.", 403)
    problem = password_problem(password)
    if not problem and password != again:
        problem = "The two passwords are not the same."
    if problem:
        return _form(request, True, problem, status=422)
    if not store.set_first_password(password):
        return PlainTextResponse("There is a password already.", 403)
    return _log_in(request, "owner", "/")


@router.post("/logout")
def log_out(request: Request):
    if request.state.session:
        with store.edit() as data:
            data["sessions"].pop(request.state.session, None)
    response = RedirectResponse("/login" if enabled else "/", 303)
    response.delete_cookie(COOKIE, path="/")
    return response


# --- Settings, "Access". The middleware lets only the owner get here. ---


@router.get("/settings/login", response_class=HTMLResponse)
def settings_login(request: Request):
    from homebase.server.settings import _page

    data = store.read() if enabled else _empty()
    return _page(
        request,
        "settings_login.html",
        login_on=enabled,
        has_reader=bool(data["reader"]),
        min=MIN_PASSWORD,
    )


@router.get("/settings/tokens", response_class=HTMLResponse)
def settings_tokens(request: Request):
    from homebase.server.settings import _page

    tokens = store.read()["tokens"] if enabled else {}
    return _page(
        request,
        "settings_tokens.html",
        login_on=enabled,
        tokens=[
            {
                "id": key,
                "name": t["name"],
                "scope": t["scope"],
                "created": time.strftime("%Y-%m-%d", time.localtime(t["created"])),
                "used": t["used"]
                and time.strftime("%Y-%m-%d", time.localtime(t["used"])),
            }
            for key, t in sorted(tokens.items(), key=lambda i: i[1]["created"])
        ],
    )


def _require_login_on() -> None:
    if not enabled:
        raise HTTPException(403, "Login is off (HOMEBASE_LOGIN=off).")


def _new_password(password: str, other: str | None, request: Request) -> str:
    """The hash of a new password. other: the hash it must differ from."""
    if problem := password_problem(password):
        raise HTTPException(422, problem)
    if other:
        # "Already used" tells what the other password is: count it as a guess.
        attempt = _attempt(_client(request))
        if verify(password, other):
            raise HTTPException(422, "Owner and reader password must not be the same.")
        _succeeded(_client(request), attempt)
    return hash_password(password)


@router.post("/api/access/password")
def change_password(request: Request, body: dict):
    _require_login_on()
    data = store.read()
    attempt = _attempt(_client(request))
    if not verify(str(body.get("current", ""))[: MAX_PASSWORD + 1], data["owner"]):
        raise HTTPException(422, "The present password is wrong.")
    _succeeded(_client(request), attempt)
    hashed = _new_password(str(body.get("password", "")), data["reader"], request)
    with store.edit() as data:
        data["owner"] = hashed
        _end_sessions(data, "owner", keep=request.state.session)
    return {"success": True}


@router.post("/api/access/reader")
def set_reader_password(request: Request, body: dict):
    _require_login_on()
    owner = store.read()["owner"]
    hashed = _new_password(str(body.get("password", "")), owner, request)
    with store.edit() as data:
        data["reader"] = hashed
        _end_sessions(data, "reader")
    return {"success": True}


@router.delete("/api/access/reader")
def remove_reader_password():
    _require_login_on()
    with store.edit() as data:
        data["reader"] = None
        _end_sessions(data, "reader")
    return {"success": True}


@router.post("/api/access/logout-everywhere")
def log_out_everywhere():
    _require_login_on()
    with store.edit() as data:
        data["sessions"] = {}
    return {"success": True}


@router.post("/api/access/tokens", status_code=201)
def new_token(body: dict):
    _require_login_on()
    name = str(body.get("name", "")).strip()
    scope = body.get("scope")
    if not name or len(name) > 100 or not name.isprintable():
        raise HTTPException(422, "A name of at most 100 characters is required.")
    if scope not in SCOPES:
        raise HTTPException(422, "The scope is sync or full.")
    token = f"hb_{secrets.token_urlsafe(32)}"
    with store.edit() as data:
        data["tokens"][secrets.token_hex(8)] = {
            "name": name,
            "scope": scope,
            "hash": _digest(token),
            "created": time.time(),
            "used": None,
        }
    return {"token": token}  # shown once: only its hash is kept


@router.delete("/api/access/tokens/{token_id}")
def revoke_token(token_id: str):
    _require_login_on()
    with store.edit() as data:
        if not data["tokens"].pop(token_id, None):
            raise HTTPException(404, "There is no such token.")
    return {"success": True}
