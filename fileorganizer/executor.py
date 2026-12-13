"""Esecuzione del piano: sposta o elimina i file, scrive il log, rimuove le cartelle vuote.
Nel log `moves[].hash` può essere null: l'hash è calcolato solo per i file che
condividono la dimensione con altri (serve a trovare i duplicati, non all'annullamento).

Le eliminazioni (azione "elimina" dei duplicati, in riordino e in "solo duplicati")
vengono dopo gli spostamenti e passano da `_delete_verified`: un secondo controllo byte
per byte con l'originale (cercato dove si trova ora), subito prima di cancellare.

Annullamento in corso: `cancel_event` è controllato prima di ogni gruppo (file
principale + sidecar), quindi un gruppo non viene mai diviso. Un singolo
spostamento già iniziato non viene interrotto. I file già spostati restano dove sono
e sono registrati nel log (stato `cancelled`).
"""

import filecmp
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from . import journal
from .fsutil import remove_empty_tree
from .models import MODE_DUPLICATES, ExecResult, EntryStatus, Plan, PlanEntry
from .progress import PHASE_DELETE, PHASE_MOVE, PhaseTracker, ProgressFn
from .scanner import LOG_DIR_NAME, is_managed_dir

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
    reason = {EntryStatus.SKIP_DUPLICATE: "duplicate",
              EntryStatus.KEPT: "sidecar_kept"}.get(entry.status, "in_place")
    record = {"path": str(entry.source), "reason": reason}
    if entry.duplicate_of:
        record["duplicate_of"] = str(entry.duplicate_of)
    return record


def _protected_dirs(plan: Plan) -> List[Path]:
    """Cartelle che la pulizia non deve mai rimuovere (radici e cartelle gestite).

    In modalità "solo duplicati" le cartelle `YYYY_MM`, `senza_data` e `duplicati`
    rimaste vuote vengono rimosse: sono protette solo la radice e la cartella dei log.
    """
    if plan.mode == MODE_DUPLICATES:
        return [plan.source_root, plan.source_root / LOG_DIR_NAME]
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


def _delete_verified(entry: PlanEntry, doomed: set, data: dict, moved_to: dict) -> str:
    """Elimina `entry` solo dopo un secondo controllo, indipendente dall'hash del piano.

    Controlli, tutti obbligatori: l'originale esiste ed è un file vero (non un link) e
    non è esso stesso tra i file da eliminare; i due percorsi non sono lo stesso file;
    le dimensioni coincidono e il contenuto è identico byte per byte. Dopo l'eliminazione
    si verifica che l'originale esista ancora.

    `moved_to` ({vecchio: nuovo}) dice dove si trova ora l'originale se è stato spostato
    nella stessa esecuzione (riordino): le eliminazioni vengono dopo gli spostamenti.

    Restituisce `deleted`, `failed` (file non toccato, errore registrato) oppure
    `abort` (l'originale è sparito dopo l'eliminazione: l'esecuzione va fermata).
    """
    path, keeper = entry.source, entry.duplicate_of
    if keeper is not None:
        keeper = Path(moved_to.get(str(keeper), keeper))

    def fail(reason: str) -> str:
        data["errors"].append({"path": str(path),
                               "message": f"non eliminato, verifica fallita: {reason}"})
        return "failed"

    if keeper is None:
        return fail("originale non indicato")
    if str(keeper) in doomed:
        return fail("l'originale è a sua volta tra i file da eliminare")
    if os.path.islink(keeper) or not os.path.isfile(keeper):
        return fail(f"originale non trovato: {keeper}")
    if os.path.islink(path):
        return fail("è un link simbolico: non viene toccato")
    if not os.path.isfile(path):
        return fail("il file non esiste più")
    try:
        if os.path.samefile(path, keeper):
            return fail("stesso file dell'originale (hard link)")
        size = os.path.getsize(path)
        if size != os.path.getsize(keeper) or not filecmp.cmp(path, keeper, shallow=False):
            return fail(f"il contenuto non coincide con l'originale {keeper}")
        os.remove(path)
    except OSError as exc:
        return fail(str(exc))
    data["deleted"].append({
        "path": str(path),
        "original": str(keeper),
        "hash": entry.hash,
        "size": size,
        "date_source": entry.date_source.value,
        "verified": "byte_a_byte",
    })
    if not os.path.isfile(keeper):
        data["errors"].append({"path": str(keeper),
                               "message": "originale non più presente dopo l'eliminazione: "
                                          "esecuzione fermata"})
        return "abort"
    return "deleted"


def execute(plan: Plan, *, dry_run: bool = False,
            progress_cb: Optional[ProgressFn] = None,
            cancel_event: Optional[threading.Event] = None,
            now: Callable[[], datetime] = datetime.now,
            log_every: int = LOG_EVERY) -> ExecResult:
    """Esegue il piano.

    Parametri:
        plan: piano già costruito (e confermato dall'utente).
        dry_run: se True non tocca il disco (niente spostamenti, log o cartelle).
        progress_cb: `cb(ProgressEvent)`: fase "Spostamento" (file) e/o "Verifica ed
            eliminazione" (gruppi); solo le fasi con lavoro; la barra riparte a ogni fase.
        cancel_event: `threading.Event` impostato per interrompere.
        now: sorgente dell'ora (iniettabile nei test).
        log_every: ogni quanti spostamenti riscrivere il log.
    """
    summary = plan.summary()
    skipped = [e for e in plan.entries
               if e.status not in (EntryStatus.MOVE, EntryStatus.DELETE)]
    move_groups = [g for g in plan.groups() if g[0].status is EntryStatus.MOVE and g[0].target]
    delete_groups = [g for g in plan.groups() if g[0].status is EntryStatus.DELETE]
    tracker = PhaseTracker(progress_cb, bool(move_groups) + bool(delete_groups))
    move_total = sum(len(g) for g in move_groups)
    result = ExecResult(dry_run=dry_run, skipped=[_skipped_record(e) for e in skipped])
    if dry_run:
        result.moved = sum(len(g) for g in move_groups)
        result.deleted = len(delete_groups)
        result.freed_bytes = summary["spazio"]
        result.summary = summary
        return result

    started = now()
    data = journal.new_log_data(plan.source_root, plan.dest_root, started,
                                {"duplicates": plan.dup_action.value, "mode": plan.mode})
    data["skipped"] = list(result.skipped)
    log_path = journal.new_log_path(plan.dest_root, started)
    if move_groups or delete_groups:
        journal.write_log(log_path, data)

    done = 0
    aborted = False
    try:
        if move_groups:
            tracker.start(PHASE_MOVE, total=move_total)
        for group in move_groups:
            if cancel_event is not None and cancel_event.is_set():
                result.cancelled = True
                break
            before = len(data["moves"]) + len(data["deleted"])
            _move_group(group, data)
            done += len(group)
            if (len(data["moves"]) + len(data["deleted"])) // log_every != before // log_every:
                journal.write_log(log_path, data)
            tracker.advance(done, group[0].source)

        doomed = {str(g[0].source) for g in delete_groups}
        moved_to = {m["original"]: m["new"] for m in data["moves"]}
        if delete_groups and not result.cancelled:
            done = 0
            tracker.start(PHASE_DELETE, total=len(delete_groups))
        for group in delete_groups:
            if result.cancelled or aborted:
                break
            if cancel_event is not None and cancel_event.is_set():
                result.cancelled = True
                break
            before = len(data["moves"]) + len(data["deleted"])
            aborted = _delete_verified(group[0], doomed, data, moved_to) == "abort"
            done += 1
            if (len(data["moves"]) + len(data["deleted"])) // log_every != before // log_every:
                journal.write_log(log_path, data)
            tracker.advance(done, group[0].source)
    except BaseException:
        # Se qualcosa va storto a metà, quello che è già successo finisce comunque nel log.
        journal.write_log(log_path, data)
        raise

    removed = remove_empty_tree(plan.source_root, _protected_dirs(plan), data["removed_junk"])
    data["removed_dirs"] = [str(p) for p in removed]
    data["status"] = journal.STATUS_CANCELLED if result.cancelled or aborted else journal.STATUS_COMPLETED
    data["finished_at"] = journal.iso(now())
    if (data["moves"] or data["deleted"] or data["removed_dirs"] or data["created_dirs"]
            or data["errors"]):
        journal.write_log(log_path, data)
        result.log_path = log_path

    result.cancelled = result.cancelled or aborted
    result.moved = len(data["moves"])
    result.deleted = len(data["deleted"])
    result.freed_bytes = sum(item["size"] for item in data["deleted"])
    result.errors = list(data["errors"])
    result.removed_dirs = removed
    result.summary = dict(summary, spostati=result.moved, eliminati=result.deleted,
                          spazio=result.freed_bytes, errori=len(result.errors))
    return result
