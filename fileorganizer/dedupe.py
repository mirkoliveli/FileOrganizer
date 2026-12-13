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
from typing import Callable, Dict, List, Optional, Tuple

from . import scanner
from .dates import DateResolver
from .hashing import HashCache
from .formats import LIVE_PHOTO_EXTENSION
from .models import (MODE_DUPLICATES, ROLE_MAIN, ROLE_SIDECAR, DateSource, DupAction, Plan,
                     PlanEntry)
from .planner import _check_cancel, _group_files, finalize

ProgressFn = Callable[[int, int, Path], None]

Member = Tuple[Path, Optional[datetime], DateSource]


def _keeper_key(member: Member, dups_dir: Path):
    """Chiave di ordinamento: il minimo è l'originale da tenere.

    Ordine dei criteri:
    1. fuori da `duplicati/` (una copia già messa da parte non è mai l'originale se
       ne esiste un'altra fuori);
    2. data più vecchia (chi non ha data viene dopo chi ce l'ha);
    3. nome file più corto;
    4. percorso, per un risultato deterministico.
    """
    path, when, _source = member
    return (dups_dir in path.parents, when is None, when or datetime.min,
            len(path.name), str(path))


def build_dedupe_plan(source, dup_action: DupAction = DupAction.MOVE,
                      resolver: Optional[DateResolver] = None, hasher=None,
                      progress_cb: Optional[ProgressFn] = None,
                      cancel_event=None) -> Plan:
    """Cerca i duplicati in `source` (tutto l'albero) e costruisce il piano.

    Non modifica nulla sul disco. Ignorati: link simbolici, file vuoti, file non
    leggibili (segnalati in `plan.notes`). I `.mov` delle Live Photo partecipano al
    confronto come possibili originali, ma non vengono mai toccati da soli. Solo i file
    con dimensione condivisa da almeno un altro vengono letti per calcolare l'hash.

    Parametri:
        source: cartella da analizzare (anche destinazione di eventuali spostamenti).
        dup_action: `MOVE` (in `duplicati/`) o `DELETE` (eliminazione definitiva).
        resolver: `DateResolver` (iniettabile nei test); serve a scegliere l'originale.
        hasher: callable `hasher(path) -> str` (default `HashCache`).
        progress_cb: `cb(fatti, totale, percorso)` durante il calcolo degli hash.
        cancel_event: `threading.Event`; se impostato solleva `PlanCancelled`.
    """
    source = Path(source)
    resolver = resolver or DateResolver()
    hasher = hasher or HashCache()
    plan = Plan(source_root=source, dest_root=source, dup_action=dup_action,
                mode=MODE_DUPLICATES)
    dups_dir = source / scanner.DUPLICATES_DIR_NAME

    found = scanner.scan(source, source, include_managed=True)
    _check_cancel(cancel_event)
    skipped_links = unreadable = 0
    sidecars_of: Dict[Path, List[Path]] = {}
    keeper_only: set = set()  # .mov di Live Photo: possibili originali, mai duplicati
    by_size: Dict[int, List[Path]] = defaultdict(list)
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
        by_size[size].append(main)
        for side in sidecars:
            try:
                side_size = side.stat().st_size
            except OSError:
                continue
            if (side.suffix.lower() == LIVE_PHOTO_EXTENSION and not side.is_symlink()
                    and side_size > 0):
                keeper_only.add(side)
                by_size[side_size].append(side)

    candidates = [(size, path) for size, paths in sorted(by_size.items())
                  if len(paths) > 1 for path in paths]
    by_hash: Dict[str, List[Path]] = defaultdict(list)
    sizes: Dict[Path, int] = {}
    for done, (size, path) in enumerate(candidates, start=1):
        _check_cancel(cancel_event)
        try:
            by_hash[hasher(path)].append(path)
            sizes[path] = size
        except OSError:
            unreadable += 1
        if progress_cb:
            progress_cb(done, len(candidates), path)

    group_id = 0
    has_sidecars = False
    for digest in sorted(by_hash):
        paths = by_hash[digest]
        if len(paths) < 2:
            continue
        members: List[Member] = []
        for path in paths:
            _check_cancel(cancel_event)
            when, how = resolver.resolve(path)
            members.append((path, when, how))
        members.sort(key=lambda m: _keeper_key(m, dups_dir))
        keeper = members[0][0]
        for path, when, how in members[1:]:
            if path in keeper_only or _same_file(path, keeper):
                continue  # sidecar (segue il suo principale) o hard link: nulla da toccare
            plan.entries.append(PlanEntry(path, ROLE_MAIN, group_id, when, how, hash=digest,
                                          size=sizes[path], is_duplicate=True,
                                          duplicate_of=keeper))
            for side in sidecars_of[path]:
                has_sidecars = True
                plan.entries.append(PlanEntry(side, ROLE_SIDECAR, group_id, when, how,
                                              is_duplicate=True, duplicate_of=keeper))
            group_id += 1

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
    finalize(plan)
    return plan


def _same_file(first: Path, second: Path) -> bool:
    """True se i due percorsi indicano lo stesso file su disco (hard link o stesso percorso)."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False
