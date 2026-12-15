"""Costruzione del piano di spostamento (nessuna modifica al disco).

Fasi di `build_plan`: scansione -> raggruppamento file principale + sidecar ->
data (cascata) -> hash e rilevamento duplicati -> `finalize` (assegna i percorsi di
arrivo). `finalize` è rieseguibile: la GUI lo richiama quando cambia l'azione sui
duplicati, perché `sposta` e `tieni entrambi` cambiano i nomi riservati.
"""

import math
import os
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple

from . import scanner
from .dates import DateResolver
from .formats import LIVE_PHOTO_EXTENSION, is_photo
from . import hashing
from .models import (MODE_DUPLICATES, PlanCancelled, ROLE_MAIN, ROLE_SIDECAR, DateSource, DupAction,
                     EntryStatus, Plan, PlanEntry)

from .progress import PHASE_COMPARE, PHASE_DATES, PHASE_SCAN, PhaseTracker, ProgressFn

# `PlanCancelled` vive in `models`; resta importabile da qui (`from .planner import PlanCancelled`).
__all__ = ["PlanCancelled", "ProgressFn"]


def _check_cancel(cancel_event) -> None:
    """Solleva `PlanCancelled` se `cancel_event` (threading.Event) è impostato."""
    if cancel_event is not None and cancel_event.is_set():
        raise PlanCancelled()


# Date sospette senza intervallo: servono almeno tanti file datati per fidarsi della distribuzione.
SUSPICIOUS_MIN_DATED = 50
SUSPICIOUS_MARGIN_YEARS = 2


def mark_suspicious(plan: Plan, has_interval: bool) -> None:
    """Imposta `PlanEntry.suspicious` (i sidecar ereditano quello del principale).

    - con intervallo scelto: sospetto il file per cui almeno una fonte è stata scartata
      (si è ripiegato su una fonte successiva);
    - senza intervallo: sospetto il file con data fuori da [anno del 2° percentile - 2,
      anno del 98° percentile + 2], calcolati sui file principali datati; nessuna
      segnalazione se sono meno di `SUSPICIOUS_MIN_DATED`.
    """
    mains = [e for e in plan.entries if e.role == ROLE_MAIN]
    low = high = None
    if not has_interval:
        years = sorted(e.date.year for e in mains if e.date is not None)
        if len(years) >= SUSPICIOUS_MIN_DATED:
            low = years[int(0.02 * (len(years) - 1))] - SUSPICIOUS_MARGIN_YEARS
            high = years[math.ceil(0.98 * (len(years) - 1))] + SUSPICIOUS_MARGIN_YEARS
    flag = {}
    for entry in mains:
        if has_interval:
            flag[entry.group_id] = bool(entry.discarded_sources)
        else:
            flag[entry.group_id] = (low is not None and entry.date is not None
                                    and not low <= entry.date.year <= high)
    for entry in plan.entries:
        entry.suspicious = flag.get(entry.group_id, False)


def resolve_dest(source: Path, dest: Optional[str]) -> Path:
    """Destinazione effettiva: quella indicata, altrimenti la cartella di origine."""
    return Path(dest).expanduser() if dest and str(dest).strip() else Path(source)


def _group_files(scan: scanner.ScanResult) -> List[Tuple[Path, List[Path]]]:
    """Abbina ogni file principale ai suoi sidecar (stesso nome base, stessa cartella).

    Principale = la prima foto del nome base (per estensione); se non c'è alcuna foto,
    il primo video. Sono sidecar `.xmp`/`.aae` e, solo se c'è una foto, il `.mov`
    abbinato (Live Photo). Sidecar senza principale restano fuori (non vengono toccati).
    """
    buckets: Dict[Tuple[Path, str], Dict[str, List[Path]]] = {}
    for path in scan.media:
        bucket = buckets.setdefault((path.parent, path.stem.lower()), {"media": [], "side": []})
        bucket["media"].append(path)
    for path in scan.sidecars:
        key = (path.parent, path.stem.lower())
        if key in buckets:
            buckets[key]["side"].append(path)

    groups: List[Tuple[Path, List[Path]]] = []
    for key in sorted(buckets):
        # Foto prima dei video, poi per estensione: il primo è quello che "adotta" i sidecar.
        media = sorted(buckets[key]["media"], key=lambda p: (not is_photo(p), p.suffix.lower()))
        live = ([p for p in media if p.suffix.lower() == LIVE_PHOTO_EXTENSION and not is_photo(p)]
                if is_photo(media[0]) else [])
        mains = [p for p in media if p not in live]
        for index, main in enumerate(mains):
            side = sorted(buckets[key]["side"] + live) if index == 0 else []
            groups.append((main, side))
    return groups


def _keeper_key(path: Path, dest: Path):
    """Chiave per scegliere l'originale tra copie identiche: vince il minimo.

    1. mai una copia già messa da parte in `duplicati/` se ce n'è un'altra;
    2. meglio una copia già ordinata (`YYYY_MM/`, `senza_data/`): l'archivio resta stabile
       e i nuovi arrivi sono le copie;
    3. a parità, il primo per percorso.
    """
    in_dups = dest / scanner.DUPLICATES_DIR_NAME in path.parents
    return (in_dups, not scanner.is_organized_path(dest, path), str(path))


def _detect_duplicates(entries: List[PlanEntry], dest: Path, hasher, tracker: PhaseTracker,
                       cancel_event=None, dest_media: Sequence[Path] = ()) -> List[Path]:
    """Calcola l'hash dove serve e marca i duplicati (in-place).

    Candidati: i file principali del piano, i `.mov` delle Live Photo (sidecar: possibili
    originali, mai marcati duplicati) e i media già in destinazione fuori dall'origine
    (`dest_media`). Solo i candidati la cui dimensione coincide con quella di almeno un
    altro vengono hashati (`hashing.hash_shared_sizes`); gli altri non vengono letti e
    il loro `PlanEntry.hash` resta None. L'originale di ogni gruppo è scelto da
    `_keeper_key`; le altre copie del piano sono duplicati. Fasi "Hash" e "Confronto".
    Restituisce i file principali non leggibili (esclusi dal confronto).
    """
    mains = sorted((e for e in entries if e.role == ROLE_MAIN), key=lambda e: str(e.source))
    items: List[Tuple[Path, int]] = []
    unreadable: List[Path] = []
    for entry in mains:
        try:
            items.append((entry.source, entry.source.stat().st_size))
        except OSError:
            unreadable.append(entry.source)
    extras = [e.source for e in entries
              if e.role == ROLE_SIDECAR and e.source.suffix.lower() == LIVE_PHOTO_EXTENSION]
    for path in list(extras) + list(dest_media):
        _check_cancel(cancel_event)
        try:
            items.append((path, path.stat().st_size))
        except OSError:
            continue
    digests, failed = hashing.hash_shared_sizes(items, hasher, tracker, cancel_event)
    unreadable.extend(p for p in failed if p in {e.source for e in mains})
    tracker.start(PHASE_COMPARE, total=len(mains))
    main_of = {e.source: e for e in mains}
    groups: Dict[str, List[Tuple[Path, Optional[PlanEntry]]]] = {}
    for path in sorted(digests, key=str):
        entry = main_of.get(path)
        if entry is not None:
            entry.hash = digests[path]
        groups.setdefault(digests[path], []).append((path, entry))
    for members in groups.values():
        _check_cancel(cancel_event)
        if len(members) < 2:
            continue
        keeper = min((path for path, _entry in members), key=lambda p: _keeper_key(p, dest))
        for path, entry in members:
            if entry is not None and path != keeper:
                entry.is_duplicate = True
                entry.duplicate_of = keeper
    return unreadable


def build_plan(source, dest=None, dup_action: DupAction = DupAction.MOVE,
               resolver: Optional[DateResolver] = None, hasher=None,
               progress_cb: Optional[ProgressFn] = None, cancel_event=None,
               min_year: Optional[int] = None, max_year: Optional[int] = None) -> Plan:
    """Scansiona TUTTO `source` (anche `YYYY_MM`, `senza_data`, `duplicati`) e costruisce il piano.
    Non modifica nulla sul disco, salvo la cache degli hash (`.fileorganizer/hash_cache.sqlite3`).
    I file già al posto giusto risultano "già a posto".
    Parametri:
        source: cartella di origine (obbligatoria).
        dest: cartella di destinazione (None = come l'origine).
        dup_action: azione globale sui duplicati.
        resolver: `DateResolver` (iniettabile nei test).
        hasher: callable `hasher(path) -> str` (default: `hashing.default_hasher`, con
            cache su disco nelle radici di origine e destinazione).
        progress_cb: `cb(ProgressEvent)`; fasi 1/4 Scansione, 2/4 Date, 3/4 Hash,
            4/4 Confronto.
        cancel_event: `threading.Event`; se impostato solleva `PlanCancelled` (anche
            a metà di un file in corso di hash).
        min_year / max_year: intervallo di anni plausibili (None = nessun limite); usati
            solo se `resolver` non è passato. Date fuori intervallo: si passa alla
            fonte successiva.
    """
    source = Path(source)
    dest_root = resolve_dest(source, str(dest) if dest else None)
    resolver = resolver or DateResolver(min_year=min_year, max_year=max_year)
    own_hasher = hasher is None
    hasher = hasher or hashing.default_hasher([source, dest_root])
    tracker = PhaseTracker(progress_cb, 4)
    plan = Plan(source_root=source, dest_root=dest_root, dup_action=dup_action)
    try:
        tracker.start(PHASE_SCAN)
        found = scanner.scan(source, dest_root, include_managed=True)  # ricontrolla TUTTO
        _check_cancel(cancel_event)
        groups = _group_files(found)
        own = {p for main, side in groups for p in [main, *side]}
        dest_media = scanner.scan_dest_media(dest_root, exclude=own)
        _check_cancel(cancel_event)
        tracker.set_total(len(own) + len(dest_media))
        tracker.advance(len(own) + len(dest_media))
        total = sum(1 + len(side) for _main, side in groups)
        done = 0
        tracker.start(PHASE_DATES, total=total)
        for gid, (main, sidecars) in enumerate(groups):
            _check_cancel(cancel_event)
            when, how, dropped = resolver.resolve_detailed(main)
            plan.entries.append(PlanEntry(main, ROLE_MAIN, gid, when, how,
                                          discarded_sources=dropped))
            for side in sidecars:
                plan.entries.append(PlanEntry(side, ROLE_SIDECAR, gid, when, how,
                                              discarded_sources=dropped))
            done += 1 + len(sidecars)
            tracker.advance(done, main)
        unreadable = _detect_duplicates(plan.entries, dest_root, hasher, tracker,
                                        cancel_event, dest_media)
        for group in plan.groups():  # i sidecar ereditano lo stato di duplicato del principale
            for entry in group[1:]:
                entry.is_duplicate, entry.duplicate_of = group[0].is_duplicate, group[0].duplicate_of
        if resolver.ffprobe_missing:
            plan.notes.append("ffprobe non trovato: per i video si usano nome file e mtime "
                              "(installare il pacchetto ffmpeg).")
        if unreadable:
            plan.notes.append(f"{len(unreadable)} file non leggibili: non confrontati per i duplicati.")
        mark_suspicious(plan, resolver.has_interval)
        finalize(plan)
        tracker.finish()
    finally:
        flush = getattr(hasher, "flush", None)
        if flush is not None:
            flush()
        if own_hasher and hasattr(hasher, "close"):
            hasher.close()
    plan.notes.extend(getattr(hasher, "notes", []))
    return plan


def _bases_dated(when: datetime) -> Iterator[str]:
    """Nomi base per un file datato: giorno, poi giorno+ora, poi giorno+ora+contatore."""
    day = when.strftime("%Y_%m_%d")
    full = when.strftime("%Y_%m_%d_%H%M%S")
    yield day
    yield full
    for number in count(2):
        yield f"{full}_{number}"


def _bases_numbered(stem: str) -> Iterator[str]:
    """Nomi base con il nome originale, poi suffisso numerico `_1`, `_2`, ..."""
    yield stem
    for number in count(1):
        yield f"{stem}_{number}"


def _key(path: Path) -> str:
    """Chiave di confronto dei percorsi riservati, insensibile a maiuscole/minuscole.

    Su exFAT/FAT/NTFS (e macOS) `a.JPG` e `a.jpg` sono lo stesso file: confrontarli
    in modo sensibile faceva fallire lo spostamento ("destinazione già esistente").
    Vale anche su filesystem sensibili: al peggio un file prende un suffisso in più.
    """
    return str(path).casefold()


def _reserve(group: List[PlanEntry], folder: Path, bases: Iterator[str],
             reserved: Set[str]) -> None:
    """Assegna ai membri del gruppo la prima base i cui percorsi sono tutti liberi.

    Un percorso è occupato se esiste su disco (e non è il file stesso) o è già stato
    riservato in questo piano (confronto insensibile a maiuscole/minuscole). Il principale e i sidecar condividono sempre la base.
    """
    own = {str(e.source) for e in group}
    for base in bases:
        targets = [folder / f"{base}{e.source.suffix}" for e in group]
        taken = any(
            _key(t) in reserved or (os.path.lexists(t) and str(t) not in own) for t in targets
        )
        if taken:
            continue
        for entry, target in zip(group, targets):
            reserved.add(_key(target))
            entry.target = target
            entry.status = EntryStatus.IN_PLACE if target == entry.source else EntryStatus.MOVE
        return


def effective_action(entry: PlanEntry, plan: Plan) -> Optional[DupAction]:
    """Azione applicabile al gruppo del principale `entry`; None se non è un duplicato."""
    if not entry.is_duplicate:
        return None
    return entry.dup_action or plan.dup_action


def finalize(plan: Plan) -> None:
    """Assegna `target` e `status` a ogni voce, in modo deterministico.

    Ordine: gruppi datati per (data, percorso), poi quelli senza data. I duplicati
    seguono la loro azione (salta / sposta in `duplicati/` / tieni entrambi / elimina;
    con "elimina" i sidecar restano dove sono). Può essere richiamata dopo ogni cambio
    di azione sui duplicati.
    """
    if plan.mode == MODE_DUPLICATES:
        _finalize_duplicates(plan)
        return
    reserved: Set[str] = set()
    dest = plan.dest_root

    def sort_key(group: List[PlanEntry]):
        main = group[0]
        return (main.date is None, main.date or datetime.min, str(main.source))

    for group in sorted(plan.groups(), key=sort_key):
        main = group[0]
        action = effective_action(main, plan)
        dups_dir = dest / scanner.DUPLICATES_DIR_NAME
        for entry in group:
            entry.target, entry.status = None, EntryStatus.MOVE
        if action is DupAction.SKIP:
            for entry in group:
                entry.status = EntryStatus.SKIP_DUPLICATE
        elif action is DupAction.DELETE:
            main.status = EntryStatus.DELETE
            for sidecar in group[1:]:
                sidecar.status = EntryStatus.KEPT
        elif action is DupAction.MOVE and dups_dir in main.source.parents:
            for entry in group:  # già messo da parte in una esecuzione precedente
                entry.target, entry.status = entry.source, EntryStatus.IN_PLACE
                reserved.add(_key(entry.source))
        elif action is DupAction.MOVE:
            _reserve(group, dups_dir, _bases_numbered(main.source.stem), reserved)
        elif main.date is None:
            _reserve(group, dest / scanner.NO_DATE_DIR_NAME,
                     _bases_numbered(main.source.stem), reserved)
        else:
            folder = dest / main.date.strftime("%Y_%m")
            _reserve(group, folder, _bases_dated(main.date), reserved)


def _finalize_duplicates(plan: Plan) -> None:
    """`finalize` della modalità "solo duplicati": le voci sono solo le copie.

    - elimina: il principale va in stato DELETE; i suoi sidecar restano dove sono
      (KEPT), perché potrebbero contenere modifiche diverse dall'originale;
    - sposta: le copie vanno in `duplicati/` con il nome attuale (suffisso `_1`, `_2`...
      se occupato), insieme ai sidecar; quelle già dentro `duplicati/` restano lì.
    Con ogni altra azione (non prevista in questa modalità) il file non viene toccato.
    """
    reserved: Set[str] = set()
    dups_dir = plan.dest_root / scanner.DUPLICATES_DIR_NAME
    for group in sorted(plan.groups(), key=lambda g: str(g[0].source)):
        main = group[0]
        action = effective_action(main, plan)
        for entry in group:
            entry.target, entry.status = None, EntryStatus.MOVE
        if action is DupAction.DELETE:
            main.status = EntryStatus.DELETE
            for sidecar in group[1:]:
                sidecar.status = EntryStatus.KEPT
        elif action is DupAction.MOVE:
            if dups_dir in main.source.parents:
                for entry in group:
                    entry.target, entry.status = entry.source, EntryStatus.IN_PLACE
                    reserved.add(_key(entry.source))
            else:
                _reserve(group, dups_dir, _bases_numbered(main.source.stem), reserved)
        else:
            for entry in group:
                entry.status = EntryStatus.SKIP_DUPLICATE


def set_global_action(plan: Plan, action: DupAction) -> None:
    """Cambia l'azione globale sui duplicati e ricalcola i percorsi."""
    plan.dup_action = action
    finalize(plan)


def set_entry_action(plan: Plan, entry: PlanEntry, action: Optional[DupAction]) -> None:
    """Imposta (o azzera con None) l'azione di un singolo duplicato e ricalcola."""
    entry.dup_action = action
    finalize(plan)
