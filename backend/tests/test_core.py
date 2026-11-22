from pathlib import Path
import shutil
from types import SimpleNamespace

from pydantic import SecretStr
import pytest
from fastapi import HTTPException

from app import git
from app.config import settings
from app.schemas import RepoCreate, UserCreate
from app.models import User
from app.security import check_password, decode_user, hash_password, issue_token
from app.rate_limit import LoginRateLimiter


def test_passwords_are_hashed_and_verifiable():
    encoded = hash_password("correct horse battery staple")
    assert encoded != "correct horse battery staple"
    assert check_password("correct horse battery staple", encoded)
    assert not check_password("wrong password", encoded)


def test_user_and_repository_input_validation():
    user = UserCreate(username="Forge-Owner", email="owner@example.com", password="a long secure password")
    assert user.username == "forge-owner"
    with pytest.raises(ValueError):
        UserCreate(username="../admin", email="owner@example.com", password="a long secure password")
    assert RepoCreate(name="good_repo").visibility == "private"
    with pytest.raises(ValueError):
        RepoCreate(name="../outside")


def test_token_is_signed_and_expires(monkeypatch):
    monkeypatch.setattr(settings, "forge_token_secret", SecretStr("test-signing-key"))
    now = [1_000.0]
    monkeypatch.setattr("app.security.time.time", lambda: now[0])
    token = issue_token(42)
    payload, signature = token.split(".")
    assert payload and signature
    user = User(id=42, username="forge-owner", email="owner@example.com", password_hash="unused", auth_version=0)

    class FakeDB:
        def scalar(self, _query):
            return user

    assert decode_user(token, FakeDB()) is user
    altered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert decode_user(payload + "." + altered_signature, FakeDB()) is None
    user.auth_version = 1
    assert decode_user(token, FakeDB()) is None
    user.auth_version = 0
    now[0] += settings.token_ttl_hours * 3600 + 1
    assert decode_user(token, FakeDB()) is None


def test_bare_repository_tree_and_path_guard(monkeypatch):
    data_dir = Path(__file__).resolve().parents[2] / ".forge-test-data"
    shutil.rmtree(data_dir, ignore_errors=True)
    monkeypatch.setattr(settings, "forge_data_dir", str(data_dir))
    repo = SimpleNamespace(storage_key="repo-key", name="test-repository", description="A repository for the test")
    try:
        git.initialize_repo(repo, readme=True)
        entries = git.list_tree(repo, "HEAD", "")
        assert [entry["name"] for entry in entries] == ["README.md"]
        assert entries[0]["type"] == "file"
        history = git.run_git(repo, "log", "--date=iso-strict", "--format=%H%x00%an%x00%ae%x00%ad%x00%s", "-n", "1", "HEAD")
        assert history.splitlines()[0].split("\0", 4)[-1] == "Initial commit"
        with pytest.raises(HTTPException):
            git.list_tree(repo, "--upload-pack=oops", "")
        with pytest.raises(HTTPException):
            git.list_tree(repo, "HEAD", "../outside")
        assert Path(git.repo_path(repo)).is_dir()
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


def test_login_rate_limiter_bounds_failed_attempts_and_expires():
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, max_clients=2)
    for now in (0.0, 1.0, 2.0):
        assert not limiter.is_limited("127.0.0.1", now)
        limiter.record_failure("127.0.0.1", now)
    assert limiter.is_limited("127.0.0.1", 3.0)
    assert not limiter.is_limited("127.0.0.1", 63.0)


def test_login_rate_limiter_caps_distinct_clients():
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, max_clients=1)
    assert not limiter.is_limited("one", 0.0)
    limiter.record_failure("one", 0.0)
    assert limiter.is_limited("two", 1.0)


