"""Locate, verify and register original source files. Originals are never modified."""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml


def load_sources(root: Path) -> list[dict]:
    with open(root / "config" / "sources.yml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)["sources"]


def file_hash(path: Path, algorithm: str = "sha256") -> str:
    digest = hashlib.new(algorithm)
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def original_dir(root: Path, source: dict) -> Path:
    path = root / "data" / "raw" / source["folder"] / "original"
    path.mkdir(parents=True, exist_ok=True)
    return path


def unpack_zips(folder: Path, wanted: set[str]) -> None:
    """Copy the expected files out of downloaded ZIPs. Existing files are never overwritten."""
    for archive in sorted(folder.glob("*.zip")):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                target = folder / Path(member.filename.replace("\\", "/")).name
                if member.is_dir() or target.name not in wanted or target.exists():
                    continue
                with zf.open(member) as src, open(target, "xb") as dst:
                    shutil.copyfileobj(src, dst)


def register_source(root: Path, source: dict) -> dict:
    """Check each expected file against the publisher's checksum and write a manifest."""
    folder = original_dir(root, source)
    unpack_zips(folder, {f["filename"] for f in source["files"]})
    present = {" ".join(p.name.split()): p for p in folder.iterdir() if p.is_file()}
    records = []
    for spec in source["files"]:
        # Repeated spaces in published names can collapse when a browser saves a file.
        path = present.get(" ".join(spec["filename"].split()))
        record = {"original_filename": spec["filename"], "download_url": spec["url"]}
        if path is None:
            records.append(record | {"status": "MISSING"})
            continue
        algorithm = "sha256" if "sha256" in spec else "md5"
        ok = file_hash(path, algorithm) == spec[algorithm]
        stat = path.stat()
        records.append(record | {
            "status": "VERIFIED" if ok else "CHECKSUM_MISMATCH",
            "local_filename": path.name,
            "file_format": path.suffix.lstrip(".").lower(),
            "file_size_bytes": stat.st_size,
            "sha256": file_hash(path),
            "verified_against": f"{algorithm}, {source.get('checksum_origin', 'publisher')}",
            "file_modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    manifest = {k: v for k, v in source.items() if k != "files"}
    manifest |= {
        "acquisition_method": "manual browser download",
        "registered_utc": datetime.now(timezone.utc).isoformat(),
        "files": records,
    }
    out = folder.parent / "source_manifest.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest
