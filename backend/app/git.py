import os
import re
import subprocess
from pathlib import Path
from fastapi import HTTPException
from app.config import settings
from app.models import Repository


def repo_path(repo: Repository) -> Path:
    root = Path(settings.forge_data_dir).resolve() / "repositories"
    path = (root / f"{repo.storage_key}.git").resolve()
    if root not in path.parents:
        raise HTTPException(500, "Invalid repository storage reference")
    return path


def run_git(repo: Repository, *args: str, timeout: int = 15) -> str:
    try:
        result = subprocess.run(["git", "--git-dir", str(repo_path(repo)), *args], check=True, capture_output=True, text=True, timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except FileNotFoundError:
        raise HTTPException(503, "Native Git is not installed on the server")
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Git operation timed out")
    except subprocess.CalledProcessError as exc:
        raise HTTPException(400, "Git operation failed") from exc
    return result.stdout


def initialize_repo(repo: Repository, readme: bool) -> None:
    path = repo_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(path)], check=True, capture_output=True, timeout=20)
        if readme:
            git = ["git", "--git-dir", str(path)]
            readme_text = f"# {repo.name}\n\n{repo.description}\n"
            blob = subprocess.run([*git, "hash-object", "-w", "--stdin"], input=readme_text, check=True, capture_output=True, text=True, timeout=20).stdout.strip()
            tree = subprocess.run([*git, "mktree", "-z"], input=f"100644 blob {blob}\tREADME.md\0".encode(), check=True, capture_output=True, timeout=20).stdout.decode().strip()
            identity = {**os.environ, "GIT_AUTHOR_NAME": "Forge", "GIT_AUTHOR_EMAIL": "forge@localhost", "GIT_COMMITTER_NAME": "Forge", "GIT_COMMITTER_EMAIL": "forge@localhost"}
            commit = subprocess.run([*git, "commit-tree", tree, "-m", "Initial commit"], check=True, capture_output=True, text=True, timeout=20, env=identity).stdout.strip()
            subprocess.run([*git, "update-ref", "refs/heads/main", commit], check=True, capture_output=True, timeout=20)
    except Exception:
        import shutil
        shutil.rmtree(path, ignore_errors=True)
        raise


def list_tree(repo: Repository, revision: str, folder: str) -> list[dict]:
    revision = validate_revision(revision)
    if folder and (folder.startswith("/") or "\\" in folder or ".." in folder.split("/") or any(part.startswith("-") for part in folder.split("/")) or ":" in folder):
        raise HTTPException(400, "Invalid repository path")
    try:
        output = run_git(repo, "ls-tree", "-z", "--full-tree", f"{revision}:{folder}" if folder else revision)
    except HTTPException:
        try:
            run_git(repo, "rev-parse", "--verify", "HEAD")
        except HTTPException:
            return []
        raise
    entries = []
    for item in output.split("\0"):
        if not item:
            continue
        meta, name = item.split("\t", 1)
        mode, kind, oid = meta.split()
        entries.append({"name": name, "type": "directory" if kind == "tree" else "file", "mode": mode, "oid": oid})
    return entries


def validate_revision(revision: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,255}", revision) or revision.startswith("-") or ".." in revision.split("/"):
        raise HTTPException(400, "Invalid Git revision")
    return revision
