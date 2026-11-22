"""Safe archive helpers for Forge's bare Git data volume."""
from __future__ import annotations

import argparse
import os
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


def validate_archive(archive: tarfile.TarFile) -> None:
    members = archive.getmembers()
    if not members:
        raise ValueError("Git archive is empty")
    seen: set[str] = set()
    for member in members:
        path = PurePosixPath(member.name)
        if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in member.name:
            raise ValueError("archive contains an unsafe path")
        if path.parts[0] != "forge-data" or len(path.parts) > 1 and path.parts[1].endswith(":"):
            raise ValueError("archive has an unexpected root directory")
        if not (member.isdir() or member.isfile()):
            raise ValueError("archive contains a link or special file")
        normalized = path.as_posix()
        if normalized in seen:
            raise ValueError("archive contains duplicate paths")
        seen.add(normalized)


def backup_git(source: str | Path, destination: str | Path) -> Path:
    source_path, destination_path = Path(source), Path(destination)
    if not source_path.is_dir():
        raise FileNotFoundError(f"Git data directory not found: {source_path}")
    if destination_path.exists():
        raise FileExistsError(f"refusing to overwrite archive: {destination_path}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(destination_path, "w:gz") as archive:
            archive.add(source_path, arcname="forge-data", recursive=True)
        with tarfile.open(destination_path, "r:gz") as archive:
            validate_archive(archive)
    except Exception:
        destination_path.unlink(missing_ok=True)
        raise
    return destination_path


def verify_git(archive_path: str | Path) -> None:
    path = Path(archive_path)
    if not path.is_file():
        raise FileNotFoundError(f"Git archive not found: {path}")
    with tarfile.open(path, "r:gz") as archive:
        validate_archive(archive)


def restore_git(archive_path: str | Path, destination: str | Path) -> Path:
    archive_path, destination_path = Path(archive_path), Path(destination)
    verify_git(archive_path)
    if destination_path.exists():
        raise FileExistsError(f"refusing to overwrite Git data directory: {destination_path}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".forge-restore-", dir=destination_path.parent) as temp:
        temp_path = Path(temp)
        with tarfile.open(archive_path, "r:gz") as archive:
            validate_archive(archive)
            for member in archive.getmembers():
                relative = PurePosixPath(member.name)
                target = temp_path.joinpath(*relative.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("archive file could not be read")
                with source, target.open("xb") as output:
                    while chunk := source.read(1024 * 1024):
                        output.write(chunk)
        extracted = temp_path / "forge-data"
        if not extracted.is_dir():
            raise ValueError("archive is missing its Git data directory")
        os.replace(extracted, destination_path)
    return destination_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up, verify, or restore Forge bare Git data.")
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup-git")
    backup.add_argument("source")
    backup.add_argument("archive")
    verify = commands.add_parser("verify-git")
    verify.add_argument("archive")
    restore = commands.add_parser("restore-git")
    restore.add_argument("archive")
    restore.add_argument("destination")
    args = parser.parse_args()
    if args.command == "backup-git":
        print(backup_git(args.source, args.archive))
    elif args.command == "verify-git":
        verify_git(args.archive)
        print("Git archive: valid")
    else:
        print(restore_git(args.archive, args.destination))


if __name__ == "__main__":
    main()
