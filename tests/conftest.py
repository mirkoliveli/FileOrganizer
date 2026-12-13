"""Fixture e helper condivisi dai test: alberi temporanei, resolver finti, snapshot.

Tutto è deterministico e isolato in `tmp_path`: nessun accesso a rete, display o ffprobe.
"""

import hashlib
import os
import struct
from datetime import datetime
from pathlib import Path

import pytest

from fileorganizer import hashing
from fileorganizer.dates import DateResolver
from fileorganizer.hashing import HashCache


def make_tree(root: Path, spec: dict) -> None:
    """Crea file in `root`. `spec`: {percorso_relativo: contenuto(str|bytes)}; chiave che
    termina con '/' = cartella vuota."""
    for rel, content in spec.items():
        path = root / rel
        if rel.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)


def snapshot(root: Path, ignore=(".fileorganizer",)):
    """Fotografia dell'albero: ({percorso: (sha256, mtime_ns)}, {cartelle}); ignora i log."""
    files, dirs = {}, set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ignore]
        rel_dir = Path(dirpath).relative_to(root)
        if str(rel_dir) != ".":
            dirs.add(str(rel_dir))
        for name in filenames:
            path = Path(dirpath) / name
            files[str(path.relative_to(root))] = (
                hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    return files, dirs


def fake_resolver(mapping: dict) -> DateResolver:
    """Resolver che legge le date da {nome_file: datetime}, senza EXIF/ffprobe/mtime reali.
    I file assenti dalla mappa risultano senza data."""
    lookup = lambda path: mapping.get(Path(path).name)
    return DateResolver(exif=lookup, video=lookup, name=lambda p: None, mtime=lambda p: None)


def make_exif_jpeg(path: Path, original=None, digitized=None) -> None:
    """Scrive un JPEG minimale con un blocco EXIF (little endian) con le date indicate
    (datetime o None). Serve a provare `exifread` su un file vero."""
    entries = []
    if original:
        entries.append((0x9003, original.strftime("%Y:%m:%d %H:%M:%S").encode() + b"\x00"))
    if digitized:
        entries.append((0x9004, digitized.strftime("%Y:%m:%d %H:%M:%S").encode() + b"\x00"))
    ifd0_size = 2 + 12 + 4
    exif_ifd_off = 8 + ifd0_size
    data_off = exif_ifd_off + 2 + 12 * len(entries) + 4
    tiff = b"II*\x00" + struct.pack("<I", 8)
    tiff += struct.pack("<H", 1) + struct.pack("<HHII", 0x8769, 4, 1, exif_ifd_off) + struct.pack("<I", 0)
    tiff += struct.pack("<H", len(entries))
    blob = b""
    for tag, value in entries:
        tiff += struct.pack("<HHII", tag, 2, len(value), data_off + len(blob))
        blob += value
    tiff += struct.pack("<I", 0) + blob
    app1 = b"Exif\x00\x00" + tiff
    path.write_bytes(b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9")


@pytest.fixture
def tree(tmp_path):
    """Radice temporanea di lavoro (`tmp_path / 'lib'`) già creata."""
    root = tmp_path / "lib"
    root.mkdir()
    return root


D = datetime  # abbreviazione per i test


@pytest.fixture(autouse=True)
def _hasher_senza_cache_su_disco(request, monkeypatch):
    """Isola i test: l'hasher predefinito usa solo la memoria (nessun `.fileorganizer`
    creato dalla cache). I test con il marker `real_cache` usano la cache vera."""
    if request.node.get_closest_marker("real_cache") is None:
        monkeypatch.setattr(hashing, "default_hasher", lambda roots: HashCache())
