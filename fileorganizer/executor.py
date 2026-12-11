"""Esecuzione del piano: sposta i file, scrive il log, rimuove le cartelle vuote.

Annullamento in corso: `cancel_event` è controllato prima di ogni gruppo (file
principale + sidecar), quindi un gruppo non viene mai diviso. Un singolo
spostamento già iniziato non viene interrotto. I file già spostati restano dove sono
e sono registrati nel log (stato `cancelled`).
"""

import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from . import journal
from .fsutil import remove_empty_tree
from .models import ExecResult, EntryStatus, Plan, PlanEntry
from .scanner import is_managed_dir

ProgressFn = Callable[[int, int, Path], None]
LOG_EVERY = 50  # riscrittura periodica del log (sicurezza in caso di crash)


def _ensure_dir(directory: Path, created: List[str]) -> None:
    """Crea `directory` e gli antenati mancanti, registrando in `created` quelli nuovi."""
    missing = []
    current = Path(directory)
    while not current.exists():
        missing.append(current)
        current = current.parent
    for path in reversed(missing):
        path.mkdir(exist_ok=True)
        created.append(str(path))


def _skipped_record(entry: PlanEntry) -> dict:
    """Voce di `skipped` del log per un file non spostato."""
    reason = "duplicate" if entry.status is EntryStatus.SKIP_DUPLICATE else "in_place"
    record = {"path": str(entry.source), "reason": reason}
    if entry.duplicate_of:
        record["duplicate_of"] = str(entry.duplicate_of)
    return record


def _protected_dirs(plan: Plan) -> List[Path]:
    """Cartelle che la pulizia non deve mai rimuovere (radici e cartelle gestite)."""
    protected = [plan.source_root, plan.dest_root]
    for base in {plan.source_root, plan.dest_root}:
        if base.is_dir():
            protected += [c for c in base.iterdir() if c.is_dir() and is_managed_dir(plan.dest_root, c)]
    return protected


def _move_group(group: List[PlanEntry], data: dict) -> int:
    """Sposta un gruppo; restituisce quanti file sono stati spostati.

    Prima verifica che nessun target esista (mai sovrascrivere): se uno esiste,
    l'intero gruppo viene saltato e registrato come errore.
    """
    busy = [e for e in group if os.path.lexists(e.target)]
    if busy:
        for entry in busy:
            data["errors"].append({"path": str(entry.source),
                                   "message": f"destinazione già esistente: {entry.target}"})
        return 0
    moved = 0
    for entry in group:
        try:
            _ensure_dir(entry.target.parent, data["created_dirs"])
            shutil.move(str(entry.source), str(entry.target))
        except OSError as exc:
            data["errors"].append({"path": str(entry.source), "message": str(exc)})
            continue
        data["moves"].append({
            "original": str(entry.source),
            "new": str(entry.target),
            "date_source": entry.date_source.value,
            "hash": entry.hash,
            "role": entry.role,
            "duplicate": entry.is_duplicate,
        })
        moved += 1
    return moved


def execute(plan: Plan, *, dry_run: bool = False,
            progress_cb: Optional[ProgressFn] = None,
            cancel_event: Optional[threading.Event] = None,
            now: Callable[[], datetime] = datetime.now,
            log_every: int = LOG_EVERY) -> ExecResult:
    """Esegue il piano.

    Parametri:
        plan: piano già costruito (e confermato dall'utente).
        dry_run: se True non tocca il disco (niente spostamenti, log o cartelle).
        progress_cb: `cb(fatti, totale, percorso)` dopo ogni file spostato.
        cancel_event: `threading.Event` impostato per interrompere.
        now: sorgente dell'ora (iniettabile nei test).
        log_every: ogni quanti spostamenti riscrivere il log.
    """
    summary = plan.summary()
    skipped = [e for e in plan.entries if e.status is not EntryStatus.MOVE]
    groups = [g for g in plan.groups() if g[0].status is EntryStatus.MOVE and g[0].target]
    total = sum(len(g) for g in groups)
    result = ExecResult(dry_run=dry_run, skipped=[_skipped_record(e) for e in skipped])
    if dry_run:
        result.moved = total
        result.summary = summary
        return result

    started = now()
    data = journal.new_log_data(plan.source_root, plan.dest_root, started,
                                {"duplicates": plan.dup_action.value})
    data["skipped"] = list(result.skipped)
    log_path = journal.new_log_path(plan.dest_root, started)
    if groups:
        journal.write_log(log_path, data)

    done = 0
    for group in groups:
        if cancel_event is not None and cancel_event.is_set():
            result.cancelled = True
            break
        before = len(data["moves"])
        _move_group(group, data)
        done += len(group)
        if len(data["moves"]) // log_every != before // log_every:
            journal.write_log(log_path, data)
        if progress_cb:
            progress_cb(done, total, group[0].source)

    removed = remove_empty_tree(plan.source_root, _protected_dirs(plan), data["removed_junk"])
    data["removed_dirs"] = [str(p) for p in removed]
    data["status"] = journal.STATUS_CANCELLED if result.cancelled else journal.STATUS_COMPLETED
    data["finished_at"] = journal.iso(now())
    if data["moves"] or data["removed_dirs"] or data["created_dirs"] or data["errors"]:
        journal.write_log(log_path, data)
        result.log_path = log_path

    result.moved = len(data["moves"])
    result.errors = list(data["errors"])
    result.removed_dirs = removed
    result.summary = dict(summary, spostati=result.moved, errori=len(result.errors))
    return result
