"""Annullamento di un'esecuzione a partire dal suo log JSON.

Passi: 1) ricrea le cartelle rimosse; 2) riporta ogni file al percorso originale, in
ordine inverso; 3) rimuove le cartelle di destinazione create e rimaste vuote;
4) marca il log come annullato. Non sovrascrive mai nulla: file mancanti od originali
occupati vengono segnalati e saltati. I file spazzatura eliminati dalla pulizia
(`removed_junk`) e i duplicati eliminati (`deleted`) non sono ripristinabili.
"""

import os
import shutil
from pathlib import Path
from typing import Optional

from . import journal
from .fsutil import remove_if_empty
from .models import UndoResult
from .progress import PHASE_UNDO, PhaseTracker, ProgressFn



class AlreadyUndoneError(ValueError):
    """Il log è già stato annullato."""


def undo(log_path, progress_cb: Optional[ProgressFn] = None) -> UndoResult:
    """Annulla l'esecuzione descritta da `log_path`.

    Parametri:
        log_path: percorso del log JSON.
        progress_cb: `cb(ProgressEvent)`, fase unica "Ripristino" (1/1), a ogni file.

    Il log viene marcato `undone` (stato `undone`) solo se non ci sono errori di I/O;
    i dettagli dell'annullamento finiscono comunque in `undo_report`.
    """
    log_path = Path(log_path)
    data = journal.read_log(log_path)
    if data.get("undone"):
        raise AlreadyUndoneError(f"log già annullato: {log_path.name}")
    result = UndoResult()

    for directory in reversed(data.get("removed_dirs", [])):  # prima i genitori
        path = Path(directory)
        if not path.exists():
            try:
                path.mkdir(parents=True, exist_ok=True)
                result.recreated_dirs.append(directory)
            except OSError as exc:
                result.errors.append({"path": directory, "message": str(exc)})

    moves = list(reversed(data.get("moves", [])))
    tracker = PhaseTracker(progress_cb, 1)
    tracker.start(PHASE_UNDO, total=len(moves))
    for index, move in enumerate(moves, start=1):
        original, new = Path(move["original"]), Path(move["new"])
        if not os.path.lexists(new):
            result.skipped_missing.append(str(new))
        elif os.path.lexists(original):
            result.skipped_busy.append(str(original))
        else:
            try:
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new), str(original))
                result.restored += 1
            except OSError as exc:
                result.errors.append({"path": str(new), "message": str(exc)})
        tracker.advance(index, original)

    junk: list = []
    for directory in reversed(data.get("created_dirs", [])):  # prima le più profonde
        if remove_if_empty(Path(directory), junk):
            result.removed_dirs.append(directory)

    result.deleted_not_restored = len(data.get("deleted", []))
    data["undo_report"] = {
        "deleted_not_restored": result.deleted_not_restored,
        "restored": result.restored,
        "skipped_missing": result.skipped_missing,
        "skipped_busy": result.skipped_busy,
        "errors": result.errors,
        "removed_dirs": result.removed_dirs,
    }
    if result.ok:
        data["undone"] = True
        data["status"] = journal.STATUS_UNDONE
    journal.write_log(log_path, data)
    return result
