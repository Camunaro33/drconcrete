"""Find the database. An online package contains a compressed copy, encrypted if the repository is public. It is unpacked once into a temporary folder."""
from __future__ import annotations

import hashlib
import io
import lzma
import os
import shutil
import tempfile
from pathlib import Path

NAME = "drconcrete.duckdb"


def is_protected(root: Path) -> bool:
    """True for a package with an encrypted database. A local database is never protected."""
    folder = root / "database"
    return (folder / f"{NAME}.xz.enc").exists() and not (folder / NAME).exists()


def encrypt(content: bytes, key: str) -> bytes:
    from cryptography.fernet import Fernet
    return Fernet(key.encode()).encrypt(content)


def database_path(root: Path, key: str | None = None) -> tuple[Path | None, bool]:
    """Return the path, and True for the online copy, where nothing can be saved. A wrong key raises ValueError."""
    folder = root / "database"
    if (folder / NAME).exists():
        return folder / NAME, False
    protected = is_protected(root)
    packed = folder / (f"{NAME}.xz.enc" if protected else f"{NAME}.xz")
    if not packed.exists():
        return None, False
    content = packed.read_bytes()
    target = Path(tempfile.gettempdir()) / f"drconcrete_{hashlib.sha256(content).hexdigest()[:16]}.duckdb"
    if protected:
        from cryptography.fernet import Fernet, InvalidToken
        try:
            content = Fernet((key or "").encode()).decrypt(content)          # checked at each start, also when the file is already unpacked
        except (InvalidToken, ValueError) as error:
            raise ValueError("The database key is missing or wrong") from error
    if not target.exists():
        handle, part = tempfile.mkstemp(dir=target.parent, prefix="drconcrete_")
        with lzma.open(io.BytesIO(content)) as source, os.fdopen(handle, "wb") as out:
            shutil.copyfileobj(source, out, 1 << 20)
        os.replace(part, target)              # complete file or nothing, also with several users
    return target, True
