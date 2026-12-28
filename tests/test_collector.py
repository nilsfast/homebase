import json
from pathlib import Path

import pytest

from homebase import collector
from homebase.collector import CollectorError, collect_docker, parse_containers


def container(
    name, *, labels=None, state="running", ports=None, bindings=None, restart="always"
):
    return {
        "Name": f"/{name}",
        "State": {"Status": state},
        "Config": {"Image": "img:1", "Labels": labels, "Env": ["PASSWORD=hunter2"]},
        "NetworkSettings": {"Ports": ports or {}},
        "HostConfig": {
            "PortBindings": bindings,
            "RestartPolicy": {"Name": restart},
        },
    }


def compose(service, **extra):
    return {
        "com.docker.compose.project": "media",
        "com.docker.compose.service": service,
        "com.docker.compose.oneoff": "False",
        **extra,
    }


def bind(port, ip="0.0.0.0"):
    return {"HostIp": ip, "HostPort": port}


def test_compose_container() -> None:
    labels = compose(
        "jellyfin",
        **{"homebase.description": "Films", "traefik.auth": "secret"},
    )
    ports = {
        "8096/tcp": [bind("8096"), bind("8096", "::")],
        "80/tcp": [bind("8080", "127.0.0.1")],
        "53/udp": [bind("53", "::1")],
        "7359/udp": None,
    }
    items = parse_containers(
        [container("media-jellyfin-1", labels=labels, ports=ports)]
    )
    assert items == [
        {
            "key": "media/jellyfin",
            "facts": {
                "name": "jellyfin",
                "project": "media",
                "image": "img:1",
                "ports": ["127.0.0.1:8080:80/tcp", "8096:8096/tcp", "[::1]:53:53/udp"],
                "state": "running",
            },
            "labels": {"description": "Films"},
        }
    ]
    assert "hunter2" not in json.dumps(items)


def test_plain_stopped_skipped_and_replicas() -> None:
    items = parse_containers(
        [
            container("solo", state="exited", bindings={"22/tcp": [bind("2222", "")]}),
            container("off", labels={"homebase.ignore": "True"}),
            container("leftover_run", restart="no"),
            container("run", labels=compose("db", **{"com.docker.compose.oneoff": "True"})),
            container("web-1", labels=compose("web"), state="exited",
                      bindings={"80/tcp": [bind("9999")]}),
            container("web-3", labels=compose("web"), ports={"80/tcp": [bind("81")]}),
            container("web-2", labels=compose("web"), ports={"80/tcp": [bind("80")]}),
        ]
    )  # fmt: skip
    assert [(i["key"], i["facts"]["state"], i["facts"]["ports"]) for i in items] == [
        ("media/web", "running", ["80:80/tcp", "81:80/tcp"]),
        ("solo", "exited", ["2222:22/tcp"]),
    ]
    assert items[1]["labels"] == {}


@pytest.fixture
def fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Put a `docker` shell script with the given ps/inspect bodies on PATH."""
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    def write(ps: str = "echo abc", inspect: str = "echo '[]'") -> None:
        script = tmp_path / "docker"
        script.write_text(
            f'#!/bin/sh\ncd {tmp_path}\nif [ "$1" = ps ]; then\n{ps}\n'
            f"else\n{inspect}\nfi\n"
        )
        script.chmod(0o755)

    return write


def fail(message: str) -> str:
    return f"echo '{message}' >&2; exit 1"


def test_no_containers(fake_docker) -> None:
    fake_docker(ps="true", inspect="exit 1")
    assert collect_docker() == []


def test_vanished_container_is_listed_again(fake_docker, tmp_path: Path) -> None:
    (tmp_path / "one.json").write_text(json.dumps([container("solo")]))
    fake_docker(
        inspect="if [ -e seen ]; then cat one.json; else touch seen; cat one.json; "
        + fail("Error: No such object: abc")
        + "; fi"
    )
    assert [i["key"] for i in collect_docker()] == ["solo"]


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ({"ps": fail("permission denied while trying to connect")}, "docker` group"),
        ({"ps": fail("Cannot connect to the Docker daemon")}, "not reachable"),
        ({"inspect": "echo '[{}]'; " + fail("boom")}, "boom"),
        ({"inspect": fail("Error: No such object: abc")}, "kept disappearing"),
        ({"inspect": "echo nonsense"}, "understand"),
        ({"inspect": "echo '[]'"}, "understand"),
        ({"inspect": "echo '[{}]'"}, "understand"),
        ({"ps": "exec sleep 5"}, "did not answer"),
    ],
)
def test_failures(fake_docker, monkeypatch, script: dict, message: str) -> None:
    monkeypatch.setattr(collector, "_TIMEOUT", 0.5)
    fake_docker(**script)
    with pytest.raises(CollectorError, match=message):
        collect_docker()


def test_docker_not_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(CollectorError, match="not found"):
        collect_docker()


def test_plain_container_without_restart_policy_needs_a_label() -> None:
    labels = {"homebase.description": "Wanted"}
    items = parse_containers(
        [container("a", restart="no"), container("b", restart="no", labels=labels)]
    )
    assert [i["key"] for i in items] == ["b"]


def test_nothing_else_leaves_the_machine() -> None:
    labels = compose(
        "app",
        **{
            "com.docker.compose.project.config_files": "/srv/SECRET.yaml",
            "com.docker.compose.project.working_dir": "/srv/SECRET",
            "traefik.auth": "SECRET",
            "homebase.description": "Photos",
        },
    )
    raw = container("app-1", labels=labels, ports={"80/tcp": [bind("80")]})
    raw["Id"] = raw["Image"] = "sha256:SECRET"
    raw["Config"]["Env"] = ["PASSWORD=SECRET"]
    raw["Config"]["Cmd"] = ["--password=SECRET"]
    raw["HostConfig"]["Binds"] = ["/srv/SECRET:/data"]
    raw["Mounts"] = [
        {"Type": "bind", "Source": "/srv/SECRET", "Destination": "/data"},
        {"Type": "volume", "Name": "SECRET", "Destination": "/db"},
    ]
    assert parse_containers([raw]) == [
        {
            "key": "media/app",
            "facts": {
                "name": "app",
                "project": "media",
                "image": "img:1",
                "ports": ["80:80/tcp"],
                "state": "running",
            },
            "labels": {"description": "Photos"},
        }
    ]
