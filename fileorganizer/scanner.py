"""Scansione ricorsiva delle cartelle: trova media e sidecar.

`scan` di default salta `.fileorganizer` e le cartelle gestite della destinazione
(`duplicati`, `senza_data`, `YYYY_MM`); con `include_managed=True` le analizza tutte.
Riordino e "solo duplicati" usano `include_managed=True`: ogni operazione ricontrolla
l'intero albero, anche i file già ordinati.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Set

from .formats import is_media, is_sidecar
from .fsutil import is_junk

LOG_DIR_NAME = ".fileorganizer"
DUPLICATES_DIR_NAME = "duplicati"
NO_DATE_DIR_NAME = "senza_data"
MONTH_DIR_RE = re.compile(r"^\d{4}_(0[1-9]|1[0-2])$")


@dataclass
class ScanResult:
    """File trovati: `media` (foto/video) e `sidecars` (.xmp, .aae), ordinati."""

    media: List[Path] = field(default_factory=list)
    sidecars: List[Path] = field(default_factory=list)


def is_managed_dir(dest_root: Path, path: Path) -> bool:
    """True se `path` è una cartella gestita direttamente sotto la radice di destinazione."""
    if path.parent != dest_root:
        return False
    name = path.name
    return name in (DUPLICATES_DIR_NAME, NO_DATE_DIR_NAME, LOG_DIR_NAME) or bool(
        MONTH_DIR_RE.match(name)
    )


def is_organized_path(dest_root: Path, path: Path) -> bool:
    """True se `path` sta dentro `YYYY_MM/` o `senza_data/` direttamente sotto `dest_root`."""
    try:
        parts = Path(path).relative_to(dest_root).parts
    except ValueError:
        return False
    return len(parts) > 1 and (parts[0] == NO_DATE_DIR_NAME or bool(MONTH_DIR_RE.match(parts[0])))


def scan(source: Path, dest: Optional[Path] = None, include_managed: bool = False) -> ScanResult:
    """Cammina ricorsivamente in `source` e restituisce media e sidecar.

    Salta `.fileorganizer` ovunque e, se `include_managed` è False, le cartelle gestite
    figlie di `dest`. Con `include_managed=True` (modalità "solo duplicati") entra anche
    in `YYYY_MM`, `senza_data` e `duplicati`: nessun file va perso di vista.
    Non segue i link simbolici a cartelle. L'ordine è deterministico.
    """
    source = Path(source)
    dest = Path(dest) if dest else source
    result = ScanResult()
    for dirpath, dirnames, filenames in os.walk(source):
        current = Path(dirpath)
        # Potatura in-place di os.walk: niente log, niente cartelle gestite della destinazione.
        dirnames[:] = sorted(
            d for d in dirnames
            if d != LOG_DIR_NAME and (include_managed or not is_managed_dir(dest, current / d))
        )
        for name in sorted(filenames):
            path = current / name
            if is_junk(name):  # es. ._IMG.jpg (AppleDouble): non è un media vero
                continue
            if is_media(name):
                result.media.append(path)
            elif is_sidecar(name):
                result.sidecars.append(path)
    return result


def scan_dest_media(dest: Path, exclude: Optional[Set[Path]] = None) -> List[Path]:
    """Elenca i media già ordinati in `dest` (cartelle YYYY_MM e senza_data).

    Esclude `duplicati/` e i percorsi in `exclude`. Serve al confronto dei duplicati.
    """
    dest = Path(dest)
    exclude = exclude or set()
    found: List[Path] = []
    if not dest.is_dir():
        return found
    for child in sorted(dest.iterdir()):
        if not child.is_dir() or child.name == DUPLICATES_DIR_NAME:
            continue
        if child.name != NO_DATE_DIR_NAME and not MONTH_DIR_RE.match(child.name):
            continue
        for dirpath, dirnames, filenames in os.walk(child):
            dirnames.sort()
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if is_media(name) and not is_junk(name) and path not in exclude:
                    found.append(path)
    return found
