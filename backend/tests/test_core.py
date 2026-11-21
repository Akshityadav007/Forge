from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import git
from app.config import settings
from app.schemas import RepoCreate, UserCreate
from app.models import User
from app.security import check_password, decode_user, hash_password, issue_token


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
    monkeypatch.setattr(settings, "forge_token_secret", "test-signing-key")
    token = issue_token(42)
    payload, signature = token.split(".")
    assert payload and signature
    user = User(id=42, username="forge-owner", email="owner@example.com", password_hash="unused")

    class FakeDB:
        def scalar(self, _query):
            return user

    assert decode_user(token, FakeDB()) is user
    altered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert decode_user(payload + "." + altered_signature, FakeDB()) is None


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


