"""Calcolo SHA-256 dei file, con cache per (percorso, dimensione, mtime)."""

import hashlib
from pathlib import Path
from typing import Dict, Tuple

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def sha256_file(path, chunk: int = CHUNK_SIZE) -> str:
    """Restituisce lo SHA-256 esadecimale del file, letto a blocchi di `chunk` byte."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


class HashCache:
    """Callable `hasher(path)` che memorizza l'hash finché il file non cambia.

    La chiave è (percorso, dimensione, mtime_ns): se il file viene modificato
    l'hash viene ricalcolato. `calls` conta i calcoli reali (utile nei test).
    """

    def __init__(self, func=sha256_file):
        """`func`: funzione di hash da usare (iniettabile)."""
        self._func = func
        self._cache: Dict[Tuple[str, int, int], str] = {}
        self.calls = 0

    def __call__(self, path) -> str:
        """Restituisce l'hash del file, usando la cache quando valida."""
        stat = Path(path).stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key not in self._cache:
            self._cache[key] = self._func(path)
            self.calls += 1
        return self._cache[key]
