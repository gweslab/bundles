#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath

from make_bundles import (
    BUILD_CACHE_NAME,
    DATA_DIR,
    MANIFEST_PATH,
    BundleError,
    build_archive,
    carried_archive,
    data_rel,
    is_timestamp,
    load_build_cache,
    load_manifest,
    save_build_cache,
    utc_timestamp,
    write_manifest,
)


SOFTWARE_DIR = DATA_DIR / "software"
SOFTWARE_JSON_NAME = "software.json"
SAFE_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]*[A-Za-z0-9_-])?")
SKIPPED_NAMES = {"thumbs.db", "desktop.ini"}
RESERVED_KEY = "launcher"
ID_LISTS = ("part_ids", "board_ids", "board_family_ids")


def software_dirs() -> list[Path]:
    if not SOFTWARE_DIR.is_dir():
        return []
    return sorted(p for p in SOFTWARE_DIR.iterdir() if p.is_dir())


def is_content(relative: Path) -> bool:
    if relative.as_posix() == SOFTWARE_JSON_NAME:
        return False
    return not any(part.startswith(".") or part.lower() in SKIPPED_NAMES for part in relative.parts)


def software_members(folder: Path) -> list[tuple[str, Path]]:
    files = sorted(p for p in folder.rglob("*") if p.is_file() and is_content(p.relative_to(folder)))
    return [(p.relative_to(folder).as_posix(), p) for p in files]


def software_archive(folder: Path) -> Path:
    return SOFTWARE_DIR / f"{folder.name}.zip"


def read_software_json(folder: Path) -> dict:
    path = folder / SOFTWARE_JSON_NAME
    if not path.is_file():
        raise BundleError(f"{data_rel(folder)} has no {SOFTWARE_JSON_NAME}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"{data_rel(path)} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise BundleError(f"{data_rel(path)} is not a JSON object")
    return data


def validate_software_json(folder: Path, info: dict, contents: list[str]) -> None:
    label = f"{folder.name}: {SOFTWARE_JSON_NAME}"
    name = info.get("name")
    if not isinstance(name, str) or not name.strip():
        raise BundleError(f"{label} needs a name")
    if RESERVED_KEY in info:
        raise BundleError(f"{label} must not contain {RESERVED_KEY!r}; CERF writes that key")
    files = info.get("files", [])
    if not isinstance(files, list):
        raise BundleError(f"{label} files must be a list")
    for entry in files:
        if not isinstance(entry, dict):
            raise BundleError(f"{label} files entries must be objects")
        file_name = entry.get("file")
        if not isinstance(file_name, str) or file_name not in contents:
            raise BundleError(f"{label} names a file that is not in the folder: {file_name!r}")
        if not isinstance(entry.get("input"), str) or not entry["input"]:
            raise BundleError(f"{label} {file_name}: input must be a non-empty string")
        for key in ID_LISTS:
            ids = entry.get(key, [])
            if not isinstance(ids, list) or not all(isinstance(x, str) and x for x in ids):
                raise BundleError(f"{label} {file_name}: {key} must be a list of strings")
        if not any(entry.get(key) for key in ID_LISTS):
            raise BundleError(f"{label} {file_name}: name the hardware in one of {', '.join(ID_LISTS)}")


def pack_software(folder: Path, old: dict, cache: dict, force: bool) -> tuple[dict, list[str]]:
    members = software_members(folder)
    archive_path = software_archive(folder)
    published = [name for name in old.get("contents") or [] if isinstance(name, str)]
    hint = f"Run 'python pull.py --blobs {folder.name}' and add your changed files."
    if not members:
        carried = carried_archive(old, data_rel(archive_path))
        if carried is None or not published:
            raise BundleError(f"{folder.name}: the folder has no files and was never published. {hint}")
        return carried, published
    names = [name for name, _ in members]
    missing = sorted(set(published) - set(names))
    if missing and not cache and not force:
        raise BundleError(
            f"{folder.name}: these published files are not local: {', '.join(missing)}. {hint} "
            "To publish the folder without them, use --force."
        )
    return build_archive(archive_path, members, cache, force), names


def build_software(folder: Path, old: dict, now: str, force: bool) -> tuple[dict, str]:
    if not SAFE_NAME.fullmatch(folder.name):
        raise BundleError(
            f"{data_rel(folder)}: use letters, digits, spaces, dots, dashes, or underscores in the folder name; "
            "it must start with a letter or digit and must not end with a space or dot"
        )
    info = read_software_json(folder)
    cache = load_build_cache(folder)
    meta, contents = pack_software(folder, old, cache, force)
    validate_software_json(folder, info, contents)
    save_build_cache(folder, {k: v for k, v in cache.items() if k == software_archive(folder).name})

    entry = {
        "name": folder.name,
        "updated_at": old.get("updated_at"),
        "archive_path": meta["archive_path"],
        "archive_sha256": meta["archive_sha256"],
        "archive_size": meta["archive_size"],
        "unpacked_size": meta["unpacked_size"],
        "contents": contents,
        "software_json": info,
    }
    if entry != old or not is_timestamp(entry["updated_at"]):
        entry["updated_at"] = now
    state = "carried" if meta.get("carried") else "reused" if meta["reused"] else "rebuilt"
    return entry, state


def remove_stale_archives(folders: list[Path]) -> None:
    if not SOFTWARE_DIR.is_dir():
        return
    current = {software_archive(folder).name for folder in folders}
    for archive in SOFTWARE_DIR.glob("*.zip"):
        if archive.name not in current:
            archive.unlink()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the CERF software list from data/software")
    parser.add_argument("--force", action="store_true",
                        help=f"Re-zip every archive, ignoring {BUILD_CACHE_NAME}, and accept missing published files.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    manifest = load_manifest()
    previous = {e["name"]: e for e in manifest.get("software") or [] if isinstance(e, dict) and "name" in e}
    now = utc_timestamp()
    folders = software_dirs()
    entries: list[dict] = []
    for folder in folders:
        entry, state = build_software(folder, previous.get(folder.name, {}), now, args.force)
        print(f"==> {folder.name} {state}", flush=True)
        entries.append(entry)
    remove_stale_archives(folders)
    write_manifest(manifest["bundles"], entries)
    print(f"Updated {data_rel(MANIFEST_PATH)} with {len(entries)} software item(s).", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BundleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
