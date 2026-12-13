"""Calcolo SHA-256 dei file: lettura a blocchi interrompibile, cache, hash "solo dove serve".

- `sha256_file` legge a blocchi da 1 MiB, controlla l'interruzione a ogni blocco e
  segnala i byte letti (avanzamento a byte);
- `HashCache` è il callable `hasher(path)`: memoria + cache su disco opzionale
  (`hashstore.HashStore`), chiave (percorso, dimensione, mtime_ns);
- `hash_shared_sizes` è la regola condivisa da Riordina e Solo duplicati: si legge
  solo il file la cui dimensione coincide con quella di almeno un altro candidato.
La cache non viene mai usata per la verifica prima dell'eliminazione (`executor`).
"""
import hashlib
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .models import PlanCancelled
from .progress import PHASE_HASH, PhaseTracker

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def sha256_file(path, chunk: int = CHUNK_SIZE, on_bytes: Optional[Callable[[int], None]] = None,
                cancel_event=None) -> str:
    """Restituisce lo SHA-256 esadecimale del file, letto a blocchi di `chunk` byte.

    A ogni blocco chiama `on_bytes(n)` e, se `cancel_event` è impostato, solleva
    `PlanCancelled` senza lasciare alcuno stato.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise PlanCancelled()
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
            if on_bytes is not None:
                on_bytes(len(block))
    return digest.hexdigest()


class HashCache:
    """Callable `hasher(path)` che memorizza l'hash finché il file non cambia.

    La chiave è (percorso, dimensione, mtime_ns): se il file viene modificato l'hash
    viene ricalcolato. Con `store` (un `HashStore`) i valori vengono letti e scritti
    anche su disco. `calls` conta i calcoli reali (utile nei test).
    """

    def __init__(self, func=sha256_file, store=None, chunk: int = CHUNK_SIZE):
        """`func`: funzione di hash (iniettabile); `store`: cache su disco opzionale."""
        self._func = func
        self._store = store
        self._chunk = chunk
        self._cache: Dict[Tuple[str, int, int], str] = {}
        self._on_bytes = None
        self._cancel_event = None
        self.calls = 0

    @property
    def notes(self) -> List[str]:
        """Avvisi della cache su disco (es. database inutilizzabile)."""
        return list(self._store.notes) if self._store is not None else []

    def configure(self, on_bytes=None, cancel_event=None) -> None:
        """Imposta (o azzera) la callback dei byte letti e l'evento di interruzione."""
        self._on_bytes = on_bytes
        self._cancel_event = cancel_event

    def peek(self, path) -> Optional[str]:
        """Hash già noto (memoria o disco) senza leggere il file; None se non c'è."""
        try:
            stat = Path(path).stat()
        except OSError:
            return None
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key not in self._cache and self._store is not None:
            found = self._store.get(Path(path), stat.st_size, stat.st_mtime_ns)
            if found:
                self._cache[key] = found
        return self._cache.get(key)

    def __call__(self, path) -> str:
        """Restituisce l'hash del file, usando la cache quando valida."""
        stat = Path(path).stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key not in self._cache and self.peek(path) is None:
            if self._func is sha256_file:
                digest = self._func(path, chunk=self._chunk, on_bytes=self._on_bytes,
                                    cancel_event=self._cancel_event)
            else:
                digest = self._func(path)
            self._cache[key] = digest
            self.calls += 1
            if self._store is not None:
                self._store.put(Path(path), stat.st_size, stat.st_mtime_ns, digest)
        return self._cache[key]

    def flush(self) -> None:
        """Scrive su disco i valori in attesa (non solleva mai)."""
        if self._store is not None:
            self._store.flush()

    def close(self) -> None:
        """Scrive e chiude la cache su disco."""
        if self._store is not None:
            self._store.close()


def default_hasher(roots: Sequence) -> HashCache:
    """Hasher predefinito: memoria + cache SQLite in `<radice>/.fileorganizer/`.

    `roots`: le cartelle di lavoro; ogni file va nella cache della radice che lo contiene.
    """
    from .hashstore import HashStore
    return HashCache(store=HashStore(roots))


def hash_shared_sizes(items: Sequence[Tuple[Path, int]], hasher,
                      tracker: Optional[PhaseTracker] = None,
                      cancel_event=None) -> Tuple[Dict[Path, str], List[Path]]:
    """Calcola l'hash solo dei file la cui dimensione è condivisa con almeno un altro.

    `items`: (percorso, dimensione) di tutti i candidati. Restituisce ({percorso: hash},
    [percorsi non leggibili]). I file con dimensione unica non vengono letti. Se l'hasher
    ha `peek`, un hash già noto vale come "fatto" senza lettura e non pesa sui byte
    totali. Fase "Hash" del `tracker`: avanza a byte. Controlla `cancel_event` a ogni
    file (e a ogni blocco, se l'hasher supporta `configure`).
    """
    counts = Counter(size for _path, size in items)
    shared = sorted(((p, s) for p, s in items if counts[s] > 1), key=lambda i: str(i[0]))
    peek = getattr(hasher, "peek", None)
    digests: Dict[Path, str] = {}
    todo: List[Tuple[Path, int]] = []
    for path, size in shared:
        found = peek(path) if peek is not None else None
        if found:
            digests[path] = found
        else:
            todo.append((path, size))
    bytes_total = sum(size for _path, size in todo)
    if tracker is not None:
        tracker.start(PHASE_HASH, total=len(shared), bytes_total=bytes_total,
                      done=len(digests))
    unreadable: List[Path] = []
    configure = getattr(hasher, "configure", None)
    if configure is not None:
        configure(on_bytes=tracker.add_bytes if tracker is not None else None,
                  cancel_event=cancel_event)
    try:
        read_bytes = 0
        done = len(digests)
        for path, size in todo:
            if cancel_event is not None and cancel_event.is_set():
                raise PlanCancelled()
            try:
                digests[path] = hasher(path)
            except OSError:
                unreadable.append(path)
            read_bytes += size
            done += 1
            if tracker is not None:
                tracker.advance(done, path, bytes_done=read_bytes)
    finally:
        if configure is not None:
            configure(on_bytes=None, cancel_event=None)
    return digests, unreadable
