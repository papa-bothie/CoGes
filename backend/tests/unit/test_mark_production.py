"""`mark_production.sh` : quelles étiquettes bougent, et quand rien ne doit bouger (ADR 0159).

`docker` est remplacé par un faux qui garde le registre dans un fichier : une ligne
`image:étiquette condensat`. Aucun appel réseau.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "deploy" / "scripts" / "mark_production.sh"
REGISTRY = "registre.test/coges"
PACKAGES = ("front", "admin", "api", "worker", "bundle")

FAKE_DOCKER = """#!/usr/bin/env python3
import json, os, sys
path = os.environ["FAKE_REGISTRY"]
tags = dict(line.split() for line in open(path))
args = sys.argv[1:]
assert args[:2] == ["buildx", "imagetools"], args
if args[2] == "inspect":
    if args[3] not in tags:
        sys.exit(1)
    print(json.dumps({"digest": tags[args[3]]}))
else:
    assert args[2:4] == ["create", "--tag"], args
    tags[args[4]] = args[5].split("@")[1]
    with open(path, "w") as out:
        out.writelines(f"{tag} {digest}\\n" for tag, digest in tags.items())
"""


def _run(tmp_path: Path, tags: dict[str, str], version: str) -> tuple[int, dict[str, str]]:
    """`tags` : étiquette → condensat, pour les cinq paquets. Rend l'état d'arrivée."""
    registry = tmp_path / "registry"
    registry.write_text(
        "".join(
            f"{REGISTRY}/{p}:{tag} {digest}\n" for p in PACKAGES for tag, digest in tags.items()
        )
    )
    return _run_on(tmp_path, registry, version)


def _run_on(tmp_path: Path, registry: Path, version: str) -> tuple[int, dict[str, str]]:
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir(exist_ok=True)
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT), version],
        env={
            "PATH": f"{docker.parent}:{os.environ['PATH']}",
            "REGISTRY": REGISTRY,
            "FAKE_REGISTRY": str(registry),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    state = dict(line.split() for line in registry.read_text().splitlines())
    return result.returncode, state


def test_first_marking_sets_production_only(tmp_path: Path) -> None:
    status, state = _run(tmp_path, {"7b852befa524": "sha256:new"}, "7b852befa524")
    assert status == 0
    for package in PACKAGES:
        assert state[f"{REGISTRY}/{package}:production"] == "sha256:new"
        assert f"{REGISTRY}/{package}:production-previous" not in state


def test_next_version_moves_the_old_one_to_previous(tmp_path: Path) -> None:
    status, state = _run(
        tmp_path,
        {"production": "sha256:old", "production-previous": "sha256:older", "v1.1.0": "sha256:new"},
        "v1.1.0",
    )
    assert status == 0
    for package in PACKAGES:
        assert state[f"{REGISTRY}/{package}:production"] == "sha256:new"
        assert state[f"{REGISTRY}/{package}:production-previous"] == "sha256:old"


def test_marking_twice_keeps_the_previous(tmp_path: Path) -> None:
    tags = {"production": "sha256:new", "production-previous": "sha256:old", "v1.1.0": "sha256:new"}
    status, state = _run(tmp_path, tags, "v1.1.0")
    assert status == 0
    assert state[f"{REGISTRY}/api:production-previous"] == "sha256:old"


def test_one_missing_image_moves_nothing(tmp_path: Path) -> None:
    registry = tmp_path / "registry"
    before = "".join(f"{REGISTRY}/{p}:v1.1.0 sha256:new\n" for p in PACKAGES if p != "bundle")
    registry.write_text(before)
    status, _ = _run_on(tmp_path, registry, "v1.1.0")
    assert status == 1
    assert registry.read_text() == before


def test_a_malformed_version_is_refused(tmp_path: Path) -> None:
    status, state = _run(tmp_path, {"latest": "sha256:new"}, "latest")
    assert status == 1
    assert f"{REGISTRY}/api:production" not in state


def test_the_manual_workflow_runs_only_from_main_and_passes_the_version_by_env() -> None:
    path = REPO / ".github" / "workflows" / "mark-production.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    job = workflow["jobs"]["mark"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert workflow["concurrency"]["group"] == "deploy-production"
    # Une saisie recopiée dans `run:` s'exécuterait : elle passe par l'environnement.
    assert all("${{" not in str(step.get("run", "")) for step in job["steps"])
