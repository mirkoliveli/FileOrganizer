"""Strutture dati condivise tra planner, executor, undo, CLI e GUI.

Contiene solo dati e piccole utilità di aggregazione, nessuna logica di filesystem.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class PlanCancelled(Exception):
    """Sollevata quando l'utente interrompe l'anteprima (anche a metà di un file in hash)."""


class DateSource(str, Enum):
    """Fonte da cui è stata ricavata la data di un file (cascata della spec)."""

    EXIF = "exif"
    VIDEO_META = "video_meta"
    FILENAME = "filename"
    MTIME = "mtime"
    NONE = "none"


class DupAction(str, Enum):
    """Azione da applicare a un file duplicato (stesso contenuto di un altro)."""

    SKIP = "skip"      # lascia il file dove sta
    MOVE = "move"      # sposta in <destinazione>/duplicati/
    KEEP = "keep"      # tieni entrambi: trattato come file normale
    DELETE = "delete"  # elimina definitivamente (non annullabile)


class EntryStatus(str, Enum):
    """Stato di una voce del piano."""

    MOVE = "move"                  # sarà spostata a `target`
    SKIP_DUPLICATE = "skip_dup"    # duplicato lasciato dov'è
    IN_PLACE = "in_place"          # già nel percorso di destinazione
    DELETE = "delete"              # sarà eliminata definitivamente
    KEPT = "kept"                  # sidecar di un file eliminato: resta dov'è (mai cancellato)


MODE_ORGANIZE = "organize"      # riordina in cartelle ANNO_MESE
MODE_DUPLICATES = "duplicates"  # cerca e gestisce solo i duplicati

ROLE_MAIN = "main"
ROLE_SIDECAR = "sidecar"


@dataclass
class PlanEntry:
    """Un file del piano di spostamento.

    Attributi:
        source: percorso attuale del file.
        role: `main` (foto/video) o `sidecar` (.xmp, .aae, .mov abbinato).
        group_id: identifica il gruppo principale + sidecar che si muove insieme.
        date / date_source: data determinata e relativa fonte (None = senza data).
        discarded_sources: fonti la cui data è stata scartata (futuro o fuori intervallo),
            in ordine di cascata.
        suspicious: True se la data è sospetta (vedi `planner.mark_suspicious`).
        hash: SHA-256 esadecimale (solo file principali).
        size: dimensione in byte (solo modalità "solo duplicati", file principali).
        is_duplicate / duplicate_of: duplicato per contenuto e file di cui è copia.
        dup_action: azione specifica per questo file (None = usa quella globale).
        target: percorso di arrivo (None se il file non viene spostato).
        status: vedi `EntryStatus`.
    """

    source: Path
    role: str
    group_id: int
    date: Optional[datetime]
    date_source: DateSource
    hash: Optional[str] = None
    size: int = 0
    is_duplicate: bool = False
    duplicate_of: Optional[Path] = None
    dup_action: Optional[DupAction] = None
    target: Optional[Path] = None
    status: EntryStatus = EntryStatus.MOVE
    discarded_sources: Tuple["DateSource", ...] = ()
    suspicious: bool = False

    @property
    def no_date(self) -> bool:
        """True se per il file non è stata trovata alcuna data."""
        return self.date is None


@dataclass
class Plan:
    """Piano completo: cosa sposterebbe l'esecuzione, senza toccare il disco.

    Attributi:
        source_root / dest_root: cartella di origine e di destinazione.
        dup_action: azione globale sui duplicati.
        entries: voci in ordine deterministico.
        notes: avvisi per l'utente (es. ffprobe mancante).
        mode: `organize` (riordino) o `duplicates` (solo duplicati: le voci sono
            soltanto le copie da gestire; gli originali non compaiono nel piano).
    """

    source_root: Path
    dest_root: Path
    dup_action: DupAction = DupAction.MOVE
    entries: List[PlanEntry] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    mode: str = MODE_ORGANIZE

    def groups(self) -> List[List[PlanEntry]]:
        """Raggruppa le voci per `group_id` mantenendo l'ordine del piano."""
        grouped: Dict[int, List[PlanEntry]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.group_id, []).append(entry)
        return list(grouped.values())

    def to_move(self) -> List[PlanEntry]:
        """Voci che l'esecuzione sposterà davvero."""
        return [e for e in self.entries if e.status is EntryStatus.MOVE and e.target]

    def to_delete(self) -> List[PlanEntry]:
        """Voci che l'esecuzione eliminerà davvero (azione "elimina" sui duplicati)."""
        return [e for e in self.entries if e.status is EntryStatus.DELETE]

    def has_work(self) -> bool:
        """True se l'esecuzione sposterebbe o eliminerebbe almeno un file."""
        return bool(self.to_move() or self.to_delete())

    def summary(self) -> Dict[str, int]:
        """Conteggi per il riepilogo: spostati, eliminati, saltati, duplicati, senza data.

        `spazio` = byte recuperati dalle eliminazioni previste.
        """
        mains = [e for e in self.entries if e.role == ROLE_MAIN]
        doomed = self.to_delete()
        return {
            "spostati": len(self.to_move()),
            "eliminati": len(doomed),
            "spazio": sum(e.size for e in doomed),
            "saltati": sum(1 for e in self.entries
                           if e.status not in (EntryStatus.MOVE, EntryStatus.DELETE)),
            "duplicati": sum(1 for e in mains if e.is_duplicate),
            "senza_data": sum(1 for e in mains if e.no_date),
            "sospette": sum(1 for e in mains if e.suspicious),
            "errori": 0,
        }


@dataclass
class ExecResult:
    """Esito di un'esecuzione (o di un dry-run).

    Attributi:
        moved: numero di file spostati (in dry-run: quelli che verrebbero spostati).
        deleted: file eliminati (in dry-run: quelli che verrebbero eliminati).
        freed_bytes: byte liberati dalle eliminazioni.
        skipped: voci non spostate (duplicati saltati, già a posto, in conflitto).
        errors: lista di dizionari {path, message}.
        cancelled: True se interrotta dall'utente.
        dry_run: True se non è stato modificato nulla.
        log_path: percorso del log scritto (None in dry-run o senza spostamenti).
        removed_dirs: cartelle vuote rimosse.
        summary: conteggi per il riepilogo finale.
    """

    moved: int = 0
    deleted: int = 0
    freed_bytes: int = 0
    skipped: List[dict] = field(default_factory=list)
    errors: List[dict] = field(default_factory=list)
    cancelled: bool = False
    dry_run: bool = False
    log_path: Optional[Path] = None
    removed_dirs: List[Path] = field(default_factory=list)
    summary: Dict[str, int] = field(default_factory=dict)


@dataclass
class UndoResult:
    """Esito di un annullamento.

    Attributi:
        restored: file riportati al percorso originale.
        skipped_missing: file spostati che non esistono più.
        skipped_busy: originali già occupati da un altro file.
        errors: errori di I/O ({path, message}).
        removed_dirs: cartelle di destinazione vuote rimosse.
        recreated_dirs: cartelle originali ricreate.
        deleted_not_restored: file eliminati definitivamente dall'operazione: non tornano.
    """

    deleted_not_restored: int = 0
    restored: int = 0
    skipped_missing: List[str] = field(default_factory=list)
    skipped_busy: List[str] = field(default_factory=list)
    errors: List[dict] = field(default_factory=list)
    removed_dirs: List[str] = field(default_factory=list)
    recreated_dirs: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True se non ci sono stati errori di I/O."""
        return not self.errors
