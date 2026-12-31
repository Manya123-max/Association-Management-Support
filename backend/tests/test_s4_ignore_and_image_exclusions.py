"""
Regression tests for S4 (.gitignore and .dockerignore exclusions):
1. .gitignore ignores .env* (including .env.backup) while keeping .env.example.
2. backend/.dockerignore and frontend/.dockerignore ignore .env*, keep .env.example,
   and exclude secrets, key/pem files, and local data files from Docker images.
"""

from pathlib import Path
import fnmatch


REPO_ROOT = Path(__file__).resolve().parents[2]


def _dockerignore_excludes(patterns: list[str], rel_path: str) -> bool:
    """Evaluate Docker-style ignore rules top-to-bottom (supports ! negations)."""
    ignored = False
    name = Path(rel_path).name
    parts = Path(rel_path).parts
    for raw in patterns:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        pat = line[1:].strip() if neg else line
        pat_norm = pat.lstrip("/").rstrip("/")

        matched = (
            fnmatch.fnmatch(rel_path, pat_norm)
            or fnmatch.fnmatch(name, pat_norm)
            or any(p == pat_norm for p in parts[:-1])
            or rel_path.startswith(pat_norm + "/")
        )
        if matched:
            ignored = not neg
    return ignored


def test_gitignore_ignores_env_files_but_keeps_env_example():
    lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert _dockerignore_excludes(lines, ".env") is True
    assert _dockerignore_excludes(lines, ".env.backup") is True
    assert _dockerignore_excludes(lines, "backend/.env.backup") is True
    assert _dockerignore_excludes(lines, ".env.example") is False
    assert _dockerignore_excludes(lines, "backend/.env.example") is False


def test_backend_dockerignore_excludes_env_secrets_and_data():
    lines = (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert _dockerignore_excludes(lines, ".env") is True
    assert _dockerignore_excludes(lines, ".env.backup") is True
    assert _dockerignore_excludes(lines, ".env.production") is True
    assert _dockerignore_excludes(lines, ".env.example") is False
    assert _dockerignore_excludes(lines, "secrets/private.pem") is True
    assert _dockerignore_excludes(lines, "my-key.pem") is True
    assert _dockerignore_excludes(lines, "data/master_unified_tickets.jsonl") is True
    assert _dockerignore_excludes(lines, "data/agent_runs.json") is True


def test_frontend_dockerignore_excludes_env_and_secrets():
    lines = (REPO_ROOT / "frontend" / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert _dockerignore_excludes(lines, ".env") is True
    assert _dockerignore_excludes(lines, ".env.backup") is True
    assert _dockerignore_excludes(lines, ".env.production") is True
    assert _dockerignore_excludes(lines, ".env.example") is False
    assert _dockerignore_excludes(lines, "secrets/cert.pem") is True
    assert _dockerignore_excludes(lines, "server.key") is True
