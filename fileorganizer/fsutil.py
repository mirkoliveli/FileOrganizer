"""Utilità di filesystem condivise da executor e undo: cartelle vuote e file spazzatura.

Una cartella è "vuota" anche se contiene solo file spazzatura (`Thumbs.db`, `.DS_Store`,
`desktop.ini`, `._*`): in quel caso questi vengono eliminati (non sono ripristinabili,
ma vengono registrati nel log) e la cartella rimossa.
"""

import os
from pathlib import Path
from typing import Iterable, List, Set

JUNK_NAMES = frozenset({"thumbs.db", ".ds_store", "desktop.ini"})


def is_junk(name: str) -> bool:
    """True per i file spazzatura ignorati nel decidere se una cartella è vuota."""
    lowered = name.lower()
    return lowered in JUNK_NAMES or name.startswith("._")


def remove_if_empty(directory: Path, removed_junk: List[str]) -> bool:
    """Rimuove `directory` se vuota o con soli file spazzatura; True se rimossa.

    Passi: elenca il contenuto; se c'è qualcosa di diverso da file spazzatura
    (o un link/sottocartella) non fa nulla; altrimenti elimina la spazzatura,
    registrandola in `removed_junk`, e fa `rmdir`.
    """
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        return False
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return False
    for entry in entries:
        if entry.is_dir(follow_symlinks=False) or not is_junk(entry.name):
            return False
    try:
        for entry in entries:
            os.unlink(entry.path)
            removed_junk.append(entry.path)
        os.rmdir(directory)
    except OSError:
        return False
    return True


def remove_empty_tree(root: Path, protected: Iterable[Path],
                      removed_junk: List[str]) -> List[Path]:
    """Rimuove le cartelle vuote sotto `root` dal basso verso l'alto.

    `root` e i percorsi in `protected` non vengono mai rimossi (né le loro radici
    se contengono altro). Restituisce le cartelle rimosse, nell'ordine di rimozione
    (le più profonde per prime).
    """
    root = Path(root)
    keep: Set[Path] = {Path(p) for p in protected} | {root}
    removed: List[Path] = []
    if not root.is_dir():
        return removed
    for dirpath, _dirs, _files in os.walk(root, topdown=False):
        current = Path(dirpath)
        if current in keep:
            continue
        if remove_if_empty(current, removed_junk):
            removed.append(current)
    return removed
