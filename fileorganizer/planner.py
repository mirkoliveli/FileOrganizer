"""Costruzione del piano di spostamento (nessuna modifica al disco).

Fasi di `build_plan`: scansione -> raggruppamento file principale + sidecar ->
data (cascata) -> hash e rilevamento duplicati -> `finalize` (assegna i percorsi di
arrivo). `finalize` è rieseguibile: la GUI lo richiama quando cambia l'azione sui
duplicati, perché `sposta` e `tieni entrambi` cambiano i nomi riservati.
"""

import os
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from . import scanner
from .dates import DateResolver
from .formats import LIVE_PHOTO_EXTENSION, is_photo
from .hashing import HashCache
from .models import (MODE_DUPLICATES, ROLE_MAIN, ROLE_SIDECAR, DateSource, DupAction,
                     EntryStatus, Plan, PlanEntry)

ProgressFn = Callable[[int, int, Path], None]


class PlanCancelled(Exception):
    """Sollevata da `build_plan` quando l'utente interrompe l'anteprima."""


def _check_cancel(cancel_event) -> None:
    """Solleva `PlanCancelled` se `cancel_event` (threading.Event) è impostato."""
    if cancel_event is not None and cancel_event.is_set():
        raise PlanCancelled()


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


def _detect_duplicates(entries: List[PlanEntry], dest: Path, hasher,
                       cancel_event=None) -> None:
    """Calcola l'hash dei file principali e marca i duplicati (in-place).

    Confronto tra tutti i file principali del piano e con i file già presenti in
    destinazione fuori dall'origine (hashati solo se la dimensione coincide con quella di
    un file del piano). Anche i `.mov` delle Live Photo (sidecar) partecipano come possibili
    originali, ma non sono mai marcati duplicati: seguono il loro file principale.
    L'originale di ogni gruppo è scelto da `_keeper_key`; le altre copie del piano sono
    duplicati. Controlla `cancel_event` a ogni file.
    """
    mains = sorted((e for e in entries if e.role == ROLE_MAIN), key=lambda e: str(e.source))
    sizes: Set[int] = {entry.source.stat().st_size for entry in mains}
    own = {e.source for e in entries}
    groups: Dict[str, List[Tuple[Path, Optional[PlanEntry]]]] = {}
    for entry in entries:  # il .mov di una Live Photo può essere l'originale di una copia
        if entry.role == ROLE_SIDECAR and entry.source.suffix.lower() == LIVE_PHOTO_EXTENSION:
            _check_cancel(cancel_event)
            try:
                if entry.source.stat().st_size in sizes:
                    groups.setdefault(hasher(entry.source), []).append((entry.source, None))
            except OSError:
                continue
    for existing in scanner.scan_dest_media(dest, exclude=own):
        _check_cancel(cancel_event)
        try:
            if existing.stat().st_size in sizes:
                groups.setdefault(hasher(existing), []).append((existing, None))
        except OSError:
            continue
    for entry in mains:
        _check_cancel(cancel_event)
        entry.hash = hasher(entry.source)
        groups.setdefault(entry.hash, []).append((entry.source, entry))
    for members in groups.values():
        if len(members) < 2:
            continue
        keeper = min((path for path, _entry in members), key=lambda p: _keeper_key(p, dest))
        for path, entry in members:
            if entry is not None and path != keeper:
                entry.is_duplicate = True
                entry.duplicate_of = keeper


def build_plan(source, dest=None, dup_action: DupAction = DupAction.MOVE,
               resolver: Optional[DateResolver] = None, hasher=None,
               progress_cb: Optional[ProgressFn] = None, cancel_event=None) -> Plan:
    """Scansiona TUTTO `source` (anche `YYYY_MM`, `senza_data`, `duplicati`) e costruisce il piano.

    Non modifica nulla sul disco. I file già al posto giusto risultano "già a posto".

    Parametri:
        source: cartella di origine (obbligatoria).
        dest: cartella di destinazione (None = come l'origine).
        dup_action: azione globale sui duplicati.
        resolver: `DateResolver` (iniettabile nei test).
        hasher: callable `hasher(path) -> str` (default `HashCache`).
        progress_cb: `cb(fatti, totale, percorso)` chiamata a ogni file analizzato.
        cancel_event: `threading.Event`; se impostato solleva `PlanCancelled`.
    """
    source = Path(source)
    dest_root = resolve_dest(source, str(dest) if dest else None)
    resolver = resolver or DateResolver()
    hasher = hasher or HashCache()
    plan = Plan(source_root=source, dest_root=dest_root, dup_action=dup_action)

    found = scanner.scan(source, dest_root, include_managed=True)  # ricontrolla TUTTO
    _check_cancel(cancel_event)
    groups = _group_files(found)
    total = sum(1 + len(side) for _main, side in groups)
    done = 0
    for gid, (main, sidecars) in enumerate(groups):
        _check_cancel(cancel_event)
        when, how = resolver.resolve(main)
        plan.entries.append(PlanEntry(main, ROLE_MAIN, gid, when, how))
        for side in sidecars:
            plan.entries.append(PlanEntry(side, ROLE_SIDECAR, gid, when, how))
        done += 1 + len(sidecars)
        if progress_cb:
            progress_cb(done, total, main)

    _detect_duplicates(plan.entries, dest_root, hasher, cancel_event)
    for group in plan.groups():  # i sidecar ereditano lo stato di duplicato del principale
        for entry in group[1:]:
            entry.is_duplicate, entry.duplicate_of = group[0].is_duplicate, group[0].duplicate_of
    if resolver.ffprobe_missing:
        plan.notes.append("ffprobe non trovato: per i video si usano nome file e mtime "
                          "(installare il pacchetto ffmpeg).")
    finalize(plan)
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
