import io
import tarfile

import pytest

from app.backup_repo import backup_git, restore_git, verify_git


def test_git_archive_round_trip_and_no_overwrite(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "objects").mkdir()
    (source / "objects" / "sample").write_bytes(b"bare git data")
    archive = backup_git(source, tmp_path / "backups" / "git.tar.gz")
    verify_git(archive)
    restored = restore_git(archive, tmp_path / "restore" / "forge-data")
    assert (restored / "objects" / "sample").read_bytes() == b"bare git data"
    with pytest.raises(FileExistsError):
        restore_git(archive, restored)


def test_git_archive_rejects_path_traversal(tmp_path):
    archive_path = tmp_path / "unsafe.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        info = tarfile.TarInfo("forge-data/../../outside")
        info.size = 4
        archive.addfile(info, io.BytesIO(b"oops"))
    with pytest.raises(ValueError, match="unsafe path"):
        verify_git(archive_path)
