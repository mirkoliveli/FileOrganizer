"""Lettura e scrittura del log JSON di ogni esecuzione.

Il log vive in `<destinazione>/.fileorganizer/log_<YYYYMMDD_HHMMSS>.json` e contiene
tutto il necessario per annullare l'operazione (vedi docs/wiki/architecture.md per lo
schema). La scrittura è atomica (file temporaneo + `os.replace`).
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .scanner import LOG_DIR_NAME

LOG_VERSION = 1
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"
STATUS_UNDONE = "undone"


def log_dir(dest: Path) -> Path:
    """Cartella dei log di una destinazione."""
    return Path(dest) / LOG_DIR_NAME


def iso(moment: datetime) -> str:
    """Data/ora in formato ISO senza frazioni di secondo."""
    return moment.replace(microsecond=0).isoformat()


def new_log_path(dest: Path, started: datetime) -> Path:
    """Percorso di un nuovo log; aggiunge `_2`, `_3`... se il nome esiste già."""
    stamp = started.strftime("%Y%m%d_%H%M%S")
    base = log_dir(dest) / f"log_{stamp}.json"
    candidate, number = base, 2
    while candidate.exists():
        candidate = base.with_name(f"log_{stamp}_{number}.json")
        number += 1
    return candidate


def new_log_data(source: Path, dest: Path, started: datetime, options: dict) -> dict:
    """Struttura iniziale del log (stato `running`, nessuno spostamento)."""
    return {
        "version": LOG_VERSION,
        "run_id": started.strftime("%Y%m%d_%H%M%S"),
        "started_at": iso(started),
        "finished_at": None,
        "status": STATUS_RUNNING,
        "source_root": str(source),
        "dest_root": str(dest),
        "options": options,
        "moves": [],
        "deleted": [],
        "created_dirs": [],
        "removed_dirs": [],
        "removed_junk": [],
        "skipped": [],
        "errors": [],
        "undone": False,
    }


def write_log(path: Path, data: dict) -> None:
    """Scrive il log in modo atomico, creando la cartella se serve."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def read_log(path: Path) -> dict:
    """Legge un log JSON."""
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def list_logs(dest: Path) -> List[Path]:
    """Log della destinazione, dal più vecchio al più recente."""
    directory = log_dir(dest)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("log_*.json"))


def is_undoable(data: dict) -> bool:
    """True se il log ha qualcosa da annullare e non è già stato annullato.

    Un log con sole eliminazioni (nessuno spostamento) non è annullabile: i file
    eliminati non tornano, quindi non ha senso offrire "annulla" (ricreerebbe solo
    cartelle vuote).
    """
    if data.get("undone"):
        return False
    if data.get("moves"):
        return True
    if data.get("deleted"):
        return False
    return bool(data.get("removed_dirs") or data.get("created_dirs"))


def last_log(dest: Path) -> Optional[Path]:
    """Il log annullabile più recente della destinazione, o None."""
    for path in reversed(list_logs(dest)):
        try:
            if is_undoable(read_log(path)):
                return path
        except (OSError, ValueError):
            continue
    return None
