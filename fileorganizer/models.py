"""Strutture dati condivise tra planner, executor, undo, CLI e GUI.

Contiene solo dati e piccole utilità di aggregazione, nessuna logica di filesystem.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional


class DateSource(str, Enum):
    """Fonte da cui è stata ricavata la data di un file (cascata della spec)."""

    EXIF = "exif"
    VIDEO_META = "video_meta"
    FILENAME = "filename"
    MTIME = "mtime"
    NONE = "none"


class DupAction(str, Enum):
    """Azione da applicare a un file duplicato (stesso contenuto di un altro)."""

    SKIP = "skip"    # lascia il file dove sta
    MOVE = "move"    # sposta in <destinazione>/duplicati/
    KEEP = "keep"    # tieni entrambi: trattato come file normale


class EntryStatus(str, Enum):
    """Stato di una voce del piano."""

    MOVE = "move"                  # sarà spostata a `target`
    SKIP_DUPLICATE = "skip_dup"    # duplicato lasciato dov'è
    IN_PLACE = "in_place"          # già nel percorso di destinazione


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
        hash: SHA-256 esadecimale (solo file principali).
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
    is_duplicate: bool = False
    duplicate_of: Optional[Path] = None
    dup_action: Optional[DupAction] = None
    target: Optional[Path] = None
    status: EntryStatus = EntryStatus.MOVE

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
    """

    source_root: Path
    dest_root: Path
    dup_action: DupAction = DupAction.SKIP
    entries: List[PlanEntry] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def groups(self) -> List[List[PlanEntry]]:
        """Raggruppa le voci per `group_id` mantenendo l'ordine del piano."""
        grouped: Dict[int, List[PlanEntry]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.group_id, []).append(entry)
        return list(grouped.values())

    def to_move(self) -> List[PlanEntry]:
        """Voci che l'esecuzione sposterà davvero."""
        return [e for e in self.entries if e.status is EntryStatus.MOVE and e.target]

    def summary(self) -> Dict[str, int]:
        """Conteggi per il riepilogo: spostati, saltati, duplicati, senza data."""
        mains = [e for e in self.entries if e.role == ROLE_MAIN]
        return {
            "spostati": len(self.to_move()),
            "saltati": sum(1 for e in self.entries if e.status is not EntryStatus.MOVE),
            "duplicati": sum(1 for e in mains if e.is_duplicate),
            "senza_data": sum(1 for e in mains if e.no_date),
            "errori": 0,
        }


@dataclass
class ExecResult:
    """Esito di un'esecuzione (o di un dry-run).

    Attributi:
        moved: numero di file spostati (in dry-run: quelli che verrebbero spostati).
        skipped: voci non spostate (duplicati saltati, già a posto, in conflitto).
        errors: lista di dizionari {path, message}.
        cancelled: True se interrotta dall'utente.
        dry_run: True se non è stato modificato nulla.
        log_path: percorso del log scritto (None in dry-run o senza spostamenti).
        removed_dirs: cartelle vuote rimosse.
        summary: conteggi per il riepilogo finale.
    """

    moved: int = 0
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
    """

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
