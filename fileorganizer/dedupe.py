"""Modalità "solo duplicati": cerca e gestisce esclusivamente i file duplicati.

Differenze rispetto al riordino (`planner.build_plan`):
- si analizza TUTTO l'albero della cartella, comprese `YYYY_MM`, `senza_data` e
  `duplicati`: nessun file deve restare fuori dal confronto;
- non si rinomina né si riordina nulla: il piano contiene solo le copie da gestire
  (spostare in `duplicati/` con il nome attuale, oppure eliminare); gli originali
  non compaiono tra le voci, restano dove sono;
- l'originale di ogni gruppo è scelto da `_keeper_key`.

Il piano è un normale `Plan` con `mode = "duplicates"`: anteprima, esecuzione, log e
annullamento riusano il resto dell'applicazione.
"""

import os
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import scanner
from .dates import DateResolver
from . import hashing
from .formats import LIVE_PHOTO_EXTENSION
from .models import (MODE_DUPLICATES, ROLE_MAIN, ROLE_SIDECAR, DateSource, DupAction, Plan,
                     PlanEntry)
from .planner import _check_cancel, _group_files, finalize, mark_suspicious

from .progress import PHASE_COMPARE, PHASE_SCAN, PhaseTracker, ProgressFn

Member = Tuple[Path, Optional[datetime], DateSource, Tuple[DateSource, ...]]


def _keeper_key(member: Member, dups_dir: Path):
    """Chiave di ordinamento: il minimo è l'originale da tenere.

    Ordine dei criteri:
    1. fuori da `duplicati/` (una copia già messa da parte non è mai l'originale se
       ne esiste un'altra fuori);
    2. data più vecchia (chi non ha data viene dopo chi ce l'ha);
    3. nome file più corto;
    4. percorso, per un risultato deterministico.
    """
    path, when = member[0], member[1]
    return (dups_dir in path.parents, when is None, when or datetime.min,
            len(path.name), str(path))


def build_dedupe_plan(source, dup_action: DupAction = DupAction.MOVE,
                      resolver: Optional[DateResolver] = None, hasher=None,
                      progress_cb: Optional[ProgressFn] = None,
                      cancel_event=None, min_year: Optional[int] = None,
                      max_year: Optional[int] = None) -> Plan:
    """Cerca i duplicati in `source` (tutto l'albero) e costruisce il piano.

    Non modifica nulla sul disco, salvo la cache degli hash
    (`.fileorganizer/hash_cache.sqlite3`). Ignorati: link simbolici, file vuoti, file non
    leggibili (segnalati in `plan.notes`). I `.mov` delle Live Photo partecipano al
    confronto come possibili originali, ma non vengono mai toccati da soli. Solo i file
    con dimensione condivisa da almeno un altro vengono letti per calcolare l'hash
    (regola condivisa con Riordina: `hashing.hash_shared_sizes`).

    Parametri:
        source: cartella da analizzare (anche destinazione di eventuali spostamenti).
        dup_action: `MOVE` (in `duplicati/`) o `DELETE` (eliminazione definitiva).
        resolver: `DateResolver` (iniettabile nei test); serve a scegliere l'originale.
        hasher: callable `hasher(path) -> str` (default: `hashing.default_hasher`).
        progress_cb: `cb(ProgressEvent)`; fasi 1/3 Scansione, 2/3 Hash, 3/3 Confronto
            (data dei gruppi di duplicati e scelta dell'originale).
        cancel_event: `threading.Event`; se impostato solleva `PlanCancelled`.
        min_year / max_year: intervallo di anni plausibili (None = nessun limite); usati
            solo se `resolver` non è passato. Le date fuori intervallo non contano
            nella scelta dell'originale (si passa alla fonte successiva).
    """
    source = Path(source)
    resolver = resolver or DateResolver(min_year=min_year, max_year=max_year)
    own_hasher = hasher is None
    hasher = hasher or hashing.default_hasher([source])
    tracker = PhaseTracker(progress_cb, 3)
    plan = Plan(source_root=source, dest_root=source, dup_action=dup_action,
                mode=MODE_DUPLICATES)
    dups_dir = source / scanner.DUPLICATES_DIR_NAME
    try:
        skipped_links, unreadable, has_sidecars = _find_duplicates(
            plan, source, dups_dir, resolver, hasher, tracker, cancel_event)
    finally:
        flush = getattr(hasher, "flush", None)
        if flush is not None:
            flush()
        if own_hasher and hasattr(hasher, "close"):
            hasher.close()
    if resolver.ffprobe_missing:
        plan.notes.append("ffprobe non trovato: per i video si usano nome file e mtime "
                          "(installare il pacchetto ffmpeg).")
    if has_sidecars:
        plan.notes.append("Con 'Elimina' i sidecar (.xmp, .aae, .mov abbinati) non vengono "
                          "mai eliminati: restano dove sono.")
    if skipped_links:
        plan.notes.append(f"{skipped_links} link simbolici ignorati.")
    if unreadable:
        plan.notes.append(f"{unreadable} file non leggibili ignorati.")
    plan.notes.extend(getattr(hasher, "notes", []))
    mark_suspicious(plan, resolver.has_interval)
    finalize(plan)
    tracker.finish()
    return plan


def _find_duplicates(plan, source, dups_dir, resolver, hasher, tracker, cancel_event):
    """Scansione, hash dove serve e confronto: riempie `plan.entries`.
    Restituisce (link simbolici ignorati, file non leggibili, ci sono sidecar).
    """
    tracker.start(PHASE_SCAN)
    found = scanner.scan(source, source, include_managed=True)
    _check_cancel(cancel_event)
    skipped_links = unreadable = 0
    sidecars_of: Dict[Path, List[Path]] = {}
    keeper_only: set = set()  # .mov di Live Photo: possibili originali, mai duplicati
    items: List[Tuple[Path, int]] = []
    for main, sidecars in _group_files(found):
        _check_cancel(cancel_event)
        try:
            if main.is_symlink():
                skipped_links += 1
                continue
            size = main.stat().st_size
        except OSError:
            unreadable += 1
            continue
        if size == 0:
            continue
        sidecars_of[main] = sidecars
        items.append((main, size))
        for side in sidecars:
            try:
                side_size = side.stat().st_size
            except OSError:
                continue
            if (side.suffix.lower() == LIVE_PHOTO_EXTENSION and not side.is_symlink()
                    and side_size > 0):
                keeper_only.add(side)
                items.append((side, side_size))
    tracker.set_total(len(items))
    tracker.advance(len(items))
    digests, failed = hashing.hash_shared_sizes(items, hasher, tracker, cancel_event)
    unreadable += len(failed)
    sizes = dict(items)
    by_hash: Dict[str, List[Path]] = defaultdict(list)
    for path in sorted(digests, key=str):
        by_hash[digests[path]].append(path)
    duplicate_groups = [sorted_paths for _d, sorted_paths in sorted(by_hash.items())
                        if len(sorted_paths) > 1]
    tracker.start(PHASE_COMPARE, total=sum(len(g) for g in duplicate_groups))
    resolved = 0
    group_id = 0
    has_sidecars = False
    for digest in sorted(by_hash):
        paths = by_hash[digest]
        if len(paths) < 2:
            continue
        members: List[Member] = []
        for path in paths:
            _check_cancel(cancel_event)
            when, how, dropped = resolver.resolve_detailed(path)
            members.append((path, when, how, dropped))
            resolved += 1
            tracker.advance(resolved, path)
        members.sort(key=lambda m: _keeper_key(m, dups_dir))
        keeper = members[0][0]
        for path, when, how, dropped in members[1:]:
            if path in keeper_only or _same_file(path, keeper):
                continue  # sidecar (segue il suo principale) o hard link: nulla da toccare
            plan.entries.append(PlanEntry(path, ROLE_MAIN, group_id, when, how, hash=digest,
                                          size=sizes[path], is_duplicate=True,
                                          duplicate_of=keeper, discarded_sources=dropped))
            for side in sidecars_of[path]:
                has_sidecars = True
                plan.entries.append(PlanEntry(side, ROLE_SIDECAR, group_id, when, how,
                                              is_duplicate=True, duplicate_of=keeper,
                                              discarded_sources=dropped))
            group_id += 1
    return skipped_links, unreadable, has_sidecars


def _same_file(first: Path, second: Path) -> bool:
    """True se i due percorsi indicano lo stesso file su disco (hard link o stesso percorso)."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False
