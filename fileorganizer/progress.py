"""Eventi di avanzamento a fasi con nome, indipendenti da Tkinter.

Ogni operazione lunga (anteprima, esecuzione, annullamento) comunica con una sola
callback `cb(evento)`. Un evento descrive la fase corrente (nome, posizione `i/N`),
i contatori (`done/total`), i byte (solo nella fase di hash) e il tempo trascorso
dall'inizio della fase. La barra riparte da zero a ogni fase.
"""
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

PHASE_SCAN = "Scansione"
PHASE_DATES = "Date"
PHASE_HASH = "Hash"
PHASE_COMPARE = "Confronto"
PHASE_MOVE = "Spostamento"
PHASE_DELETE = "Verifica ed eliminazione"
PHASE_UNDO = "Ripristino"


@dataclass(frozen=True)
class ProgressEvent:
    """Fotografia dell'avanzamento. `total == 0` indica una fase di durata indeterminata."""
    phase: str
    phase_index: int  # a partire da 1
    phase_count: int
    done: int = 0
    total: int = 0
    bytes_done: int = 0
    bytes_total: int = 0  # > 0 solo nella fase di hash
    path: Optional[Path] = None
    elapsed: float = 0.0  # secondi dall'inizio della fase


ProgressFn = Callable[[ProgressEvent], None]


class PhaseTracker:
    """Costruisce gli eventi e li inoltra a `cb`; senza `cb` non fa nulla.

    `start` e `advance` emettono sempre un evento; `add_bytes` (chiamata a ogni blocco
    letto) è limitata a un evento ogni `min_interval` secondi per non inondare la GUI.
    """

    def __init__(self, cb: Optional[ProgressFn], phase_count: int,
                 clock: Callable[[], float] = time.monotonic, min_interval: float = 0.1):
        self._cb = cb
        self._phase_count = phase_count
        self._clock = clock
        self._min_interval = min_interval
        self._index = 0
        self._name = ""
        self._t0 = 0.0
        self._last_emit = float("-inf")
        self._done = self._total = self._bytes_done = self._bytes_total = 0
        self._path: Optional[Path] = None
        self._last_event: Optional[ProgressEvent] = None

    def _emit(self) -> None:
        """Invia l'evento con lo stato corrente."""
        now = self._clock()
        self._last_emit = now
        if self._cb is None:
            return
        self._last_event = ProgressEvent(
            self._name, self._index, self._phase_count, self._done, self._total,
            self._bytes_done, self._bytes_total, self._path, now - self._t0)
        self._cb(self._last_event)

    def start(self, name: str, total: int = 0, bytes_total: int = 0, done: int = 0,
              bytes_done: int = 0) -> None:
        """Inizia una nuova fase (incrementa l'indice) ed emette l'evento iniziale."""
        self._index += 1
        self._name = name
        self._t0 = self._clock()
        self._done, self._total = done, total
        self._bytes_done, self._bytes_total = bytes_done, bytes_total
        self._path = None
        self._last_event = None
        self._emit()

    def advance(self, done: int, path: Optional[Path] = None,
                bytes_done: Optional[int] = None) -> None:
        """Evento per file; `bytes_done` è assoluto (la barra resta monotona)."""
        self._done = done
        self._path = path if path is not None else self._path
        if bytes_done is not None:
            self._bytes_done = bytes_done
        self._emit()

    def add_bytes(self, count: int) -> None:
        """Somma `count` byte letti dentro un file (evento limitato nel tempo)."""
        self._bytes_done += count
        if self._clock() - self._last_emit >= self._min_interval:
            self._emit()

    def set_total(self, total: int) -> None:
        """Aggiorna il totale della fase corrente (senza emettere)."""
        self._total = total

    def finish(self) -> None:
        """Chiude la fase corrente: emette `done == total` se l'ultimo evento non lo era."""
        if self._cb is None or self._index == 0:
            return
        last = self._last_event
        if last is None or last.done != self._total or last.bytes_done != self._bytes_done:
            self._done = self._total
            self._emit()
