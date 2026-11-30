"""Sube el código del proyecto a un repositorio de GitHub sin necesidad de git (API de GitHub vía `gh`).

Uso:  python build/publish_github.py <gh.exe> <propietario/repositorio> "<mensaje del commit>"

Crea UN commit con todos los archivos del proyecto (los que no excluye la lista de abajo)
encima de la rama principal. El repositorio debe existir y tener al menos un commit.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", "instalador", "dist", ".venv", "licencias_tmp", ".git",
                "selftest", ".claude"}   # selftest: capturas de la autoprueba (muestran datos del equipo)
EXCLUDE_FILES = {"selftest.json"}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".tmp", ".log"}


def files() -> list[Path]:
    out = []
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if (p.is_dir() or any(part in EXCLUDE_DIRS for part in rel.parts) or p.suffix.lower() in EXCLUDE_SUFFIX
                or p.name in EXCLUDE_FILES):
            continue
        out.append(p)
    return out


def gh_api(gh: str, path: str, method: str = "GET", body: dict | None = None) -> dict:
    cmd = [gh, "api", path, "--method", method]
    tmp = None
    if body is not None:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(body, tmp)
        tmp.close()
        cmd += ["--input", tmp.name]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    finally:
        if tmp:
            Path(tmp.name).unlink(missing_ok=True)
    if res.returncode != 0:
        raise RuntimeError(f"gh api {method} {path} falló: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout) if res.stdout.strip() else {}


def main(gh: str, repo: str, message: str, replace_head: bool = False) -> None:
    """replace_head=True sustituye el último commit (para retirar algo subido por error)."""
    info = gh_api(gh, f"repos/{repo}")
    branch = info["default_branch"]
    head = gh_api(gh, f"repos/{repo}/git/ref/heads/{branch}")["object"]["sha"]
    parents = [p["sha"] for p in gh_api(gh, f"repos/{repo}/git/commits/{head}")["parents"]] if replace_head else [head]
    tree = []
    all_files = files()
    for i, f in enumerate(all_files, 1):
        blob = gh_api(gh, f"repos/{repo}/git/blobs", "POST",
                      {"content": base64.b64encode(f.read_bytes()).decode(), "encoding": "base64"})
        rel = f.relative_to(ROOT).as_posix()
        tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        print(f"[{i}/{len(all_files)}] {rel}", flush=True)
    new_tree = gh_api(gh, f"repos/{repo}/git/trees", "POST", {"tree": tree})  # sin base_tree: sustituye todo
    commit = gh_api(gh, f"repos/{repo}/git/commits", "POST",
                    {"message": message, "tree": new_tree["sha"], "parents": parents})
    gh_api(gh, f"repos/{repo}/git/refs/heads/{branch}", "PATCH", {"sha": commit["sha"], "force": replace_head})
    print(f"Commit {commit['sha'][:10]} en {repo}@{branch} con {len(tree)} archivos")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], "--replace-head" in sys.argv[4:])
