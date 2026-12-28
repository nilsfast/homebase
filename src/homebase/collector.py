"""Reads this machine's Docker containers for `homebase sync docker`.

The server marks every record that is not listed as missing, so this module
returns a complete list or raises CollectorError. It must not import the server
or core.config, which open the database.

Only `homebase.*` labels leave the machine: other labels and environment
variables often contain secrets.
"""

import json
import subprocess

_TIMEOUT = 30
# A container can be removed between `ps` and `inspect`; then list again.
_ATTEMPTS = 3
_PREFIX = "homebase."
_COMPOSE = "com.docker.compose."


class CollectorError(Exception):
    """Docker could not be read completely. Nothing may be sent."""


def collect_docker() -> list[dict]:
    """The `items` of the sync payload for all containers on this machine."""
    for _ in range(_ATTEMPTS):
        ids = _docker("ps", "-aq", "--no-trunc").stdout.split()
        if not ids:
            return []
        result = _docker("inspect", *ids, check=False)
        if result.returncode == 0:
            break
        if "no such" not in result.stderr.lower():
            raise _failure(result.stderr)
    else:
        raise CollectorError(
            "Containers kept disappearing while Docker was being read. "
            "Run the command again."
        )

    try:
        containers = json.loads(result.stdout)
        if len(containers) != len(ids):
            raise ValueError("incomplete")
        return parse_containers(containers)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        # The output is not quoted: it contains environment variables.
        raise CollectorError(
            "Could not understand the output of `docker inspect`. "
            "Check that `docker` on this machine is a current Docker CLI."
        ) from exc


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["docker", *args],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT,
        )
    except FileNotFoundError as exc:
        raise CollectorError(
            "The `docker` command was not found. Run this on a Docker host, "
            "and check that PATH includes Docker (cron has a very short PATH)."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise CollectorError(
            f"Docker did not answer within {_TIMEOUT} seconds. "
            "Check `docker ps` and `systemctl status docker`."
        ) from exc
    except OSError as exc:
        raise CollectorError(f"Could not run `docker`: {exc}") from exc
    if check and result.returncode != 0:
        raise _failure(result.stderr)
    return result


def _failure(stderr: str) -> CollectorError:
    detail = stderr.strip()[-500:] or "no error message"
    if "permission denied" in detail.lower():
        hint = (
            "This user may not use Docker. Add it to the `docker` group "
            "(which amounts to root access), then log in again."
        )
    elif "daemon" in detail.lower():
        hint = (
            "The Docker daemon is not reachable. Start it with "
            "`sudo systemctl start docker`, or check DOCKER_HOST."
        )
    else:
        hint = "Docker reported an error."
    return CollectorError(f"{hint}\nDocker said: {detail}")


def parse_containers(inspect_json: list[dict]) -> list[dict]:
    """Turn `docker inspect` output into sync items, one per key."""
    groups: dict[str, list[dict]] = {}
    for container in inspect_json:
        labels = container["Config"].get("Labels") or {}
        if (
            labels.get(_COMPOSE + "oneoff", "").lower() == "true"
            or labels.get(_PREFIX + "ignore", "").strip().lower() == "true"
        ):
            continue
        name = container["Name"].removeprefix("/")
        project = labels.get(_COMPOSE + "project")
        service = labels.get(_COMPOSE + "service")
        compose = bool(project and service)
        restart = container["HostConfig"].get("RestartPolicy") or {}
        if (
            not compose
            and restart.get("Name", "no") in ("", "no")
            and not any(k.startswith(_PREFIX) for k in labels)
        ):
            continue  # a leftover of `docker run`, not something meant to stay
        key = f"{project}/{service}" if compose else name
        groups.setdefault(key, []).append(
            {
                "sort": (container["State"]["Status"] != "running", name),
                "name": service if compose else name,
                "project": project if compose else None,
                "image": container["Config"]["Image"],
                "state": container["State"]["Status"],
                "ports": _ports(container),
                "labels": {
                    k.removeprefix(_PREFIX): v
                    for k, v in labels.items()
                    if k.startswith(_PREFIX) and k not in (_PREFIX, _PREFIX + "ignore")
                },
            }
        )

    items = []
    for key, replicas in sorted(groups.items()):
        replicas.sort(key=lambda r: r["sort"])
        best = replicas[0]  # a running one, if there is any
        # Stopped replicas only count when none is running.
        alike = [r for r in replicas if r["sort"][0] == best["sort"][0]]
        items.append(
            {
                "key": key,
                "facts": {
                    "name": best["name"],
                    "project": best["project"],
                    "image": best["image"],
                    "ports": sorted({p for r in alike for p in r["ports"]}),
                    "state": best["state"],
                },
                "labels": best["labels"],
            }
        )
    return items


def _ports(container: dict) -> set[str]:
    """Published ports as "8096:8096/tcp" or "127.0.0.1:8080:80/tcp"."""

    def published(mapping: dict | None) -> set[str]:
        ports = set()
        for inside, bindings in (mapping or {}).items():
            for binding in bindings or []:
                outside = binding.get("HostPort")
                if not outside:
                    continue
                ip = binding.get("HostIp") or ""
                if ip in ("0.0.0.0", "::"):
                    ip = ""
                elif ":" in ip:
                    ip = f"[{ip}]"
                ports.add(f"{ip}:{outside}:{inside}" if ip else f"{outside}:{inside}")
        return ports

    # A stopped container has no live ports, so fall back to the configured ones
    # to keep the documentation from emptying whenever something is switched off.
    return published(container["NetworkSettings"].get("Ports")) or published(
        container["HostConfig"].get("PortBindings")
    )
