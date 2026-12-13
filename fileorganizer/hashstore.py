"""Cache degli hash su disco (SQLite, libreria standard).

File: `<cartella di lavoro>/.fileorganizer/hash_cache.sqlite3`. Ogni file è registrato
nella cache della radice che lo contiene (la più profonda), con percorso RELATIVO: la
cache viaggia con il disco anche se cambia il punto di mount. Chiave valida solo se
coincidono percorso, dimensione e `mtime_ns`.

Robustezza: qualsiasi errore (database corrotto, bloccato, cartella in sola lettura,
versione sconosciuta) disattiva la cache di quella radice con un solo avviso in `notes`;
non solleva mai e si continua calcolando gli hash. La connessione è aperta pigramente
nel thread che la usa. Scrittura a lotti.
"""
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .scanner import LOG_DIR_NAME

CACHE_FILE_NAME = "hash_cache.sqlite3"
SCHEMA_VERSION = 1


class _RootState:
    """Stato della cache di una radice: connessione, righe in attesa, disattivazione."""

    def __init__(self, root: Path):
        self.root = root
        self.conn: Optional[sqlite3.Connection] = None
        self.pending: List[Tuple[str, int, int, str]] = []
        self.disabled = False


class HashStore:
    """Archivio persistente degli hash, con interfaccia `get`/`put`/`flush`/`close`."""

    def __init__(self, roots: Sequence, batch_size: int = 500, timeout: float = 1.0):
        unique = list(dict.fromkeys(Path(r) for r in roots))  # radici senza doppioni
        self._states: List[_RootState] = [_RootState(r) for r in unique]
        self._batch = batch_size
        self._timeout = timeout
        self.notes: List[str] = []

    def _state_for(self, path: Path) -> Optional[Tuple[_RootState, str]]:
        """Radice più profonda che contiene `path` e chiave relativa; None se fuori."""
        best: Optional[Tuple[_RootState, str]] = None
        for state in self._states:
            try:
                rel = path.relative_to(state.root).as_posix()
            except ValueError:
                continue
            if best is None or len(state.root.parts) > len(best[0].root.parts):
                best = (state, rel)
        return best

    def _disable(self, state: _RootState, exc: Exception) -> None:
        """Disattiva la cache della radice, scarta i dati in attesa e annota l'avviso."""
        state.disabled = True
        state.pending.clear()
        if state.conn is not None:
            try:
                state.conn.close()
            except sqlite3.Error:
                pass
            state.conn = None
        self.notes.append(f"Cache degli hash non disponibile in {state.root}: "
                          f"si calcola senza cache.")

    def _connect(self, state: _RootState, create: bool) -> Optional[sqlite3.Connection]:
        """Connessione della radice (aperta alla prima richiesta); None se non disponibile."""
        if state.disabled:
            return None
        if state.conn is not None:
            return state.conn
        folder = state.root / LOG_DIR_NAME
        db_path = folder / CACHE_FILE_NAME
        try:
            if not db_path.exists():
                if not create:
                    return None
                folder.mkdir(exist_ok=True)
            conn = sqlite3.connect(str(db_path), timeout=self._timeout)
            state.conn = conn
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise sqlite3.DatabaseError("versione della cache sconosciuta")
            conn.execute("CREATE TABLE IF NOT EXISTS hashes (path TEXT PRIMARY KEY, "
                         "size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, "
                         "sha256 TEXT NOT NULL)")
            if version == 0:
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.commit()
            return conn
        except (sqlite3.Error, OSError) as exc:
            self._disable(state, exc)
            return None

    def get(self, path: Path, size: int, mtime_ns: int) -> Optional[str]:
        """Hash registrato se coincidono dimensione e mtime_ns; altrimenti None."""
        found = self._state_for(Path(path))
        if found is None:
            return None
        state, rel = found
        for item in state.pending:  # valori non ancora scritti
            if item[0] == rel and item[1] == size and item[2] == mtime_ns:
                return item[3]
        conn = self._connect(state, create=False)
        if conn is None:
            return None
        try:
            row = conn.execute("SELECT size, mtime_ns, sha256 FROM hashes WHERE path=?",
                               (rel,)).fetchone()
        except (sqlite3.Error, OSError) as exc:
            self._disable(state, exc)
            return None
        if row and row[0] == size and row[1] == mtime_ns:
            return row[2]
        return None

    def put(self, path: Path, size: int, mtime_ns: int, digest: str) -> None:
        """Mette in coda l'hash; ogni `batch_size` voci scrive un lotto in una transazione."""
        found = self._state_for(Path(path))
        if found is None or found[0].disabled:
            return
        state, rel = found
        state.pending.append((rel, size, mtime_ns, digest))
        if len(state.pending) >= self._batch:
            self._write(state)

    def _write(self, state: _RootState) -> None:
        """Scrive le righe in attesa di una radice in un'unica transazione."""
        if not state.pending or state.disabled:
            return
        conn = self._connect(state, create=True)
        if conn is None:
            return
        try:
            conn.executemany("INSERT OR REPLACE INTO hashes(path, size, mtime_ns, sha256) "
                             "VALUES (?, ?, ?, ?)", state.pending)
            conn.commit()
            state.pending.clear()
        except (sqlite3.Error, OSError) as exc:
            self._disable(state, exc)

    def flush(self) -> None:
        """Scrive tutti i lotti in attesa (non solleva mai)."""
        for state in self._states:
            self._write(state)

    def close(self) -> None:
        """Scrive i lotti in attesa e chiude le connessioni."""
        self.flush()
        for state in self._states:
            if state.conn is not None:
                try:
                    state.conn.close()
                except sqlite3.Error:
                    pass
                state.conn = None
