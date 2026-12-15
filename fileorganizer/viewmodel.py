"""Formattazione del piano per l'anteprima (GUI e CLI), senza dipendere da Tkinter.

Qui vive tutta la logica di presentazione con rami (etichette, tag di evidenziazione),
così è testabile da terminale; i widget restano un involucro sottile.
"""

from dataclasses import dataclass
import math
from pathlib import Path
from typing import List, Optional, Tuple

from .models import (MODE_DUPLICATES, DateSource, DupAction, EntryStatus, Plan, PlanEntry,
                     ROLE_MAIN)
from .planner import effective_action
from .progress import PHASE_HASH, ProgressEvent

COLUMNS: Tuple[str, ...] = ("Percorso originale", "Filename originale", "Percorso nuovo",
                            "Filename nuovo", "Fonte data", "Duplicato", "Stato")

SOURCE_LABELS = {
    DateSource.EXIF: "EXIF",
    DateSource.VIDEO_META: "Metadati video",
    DateSource.FILENAME: "Nome file",
    DateSource.MTIME: "Data modifica",
    DateSource.NONE: "Nessuna",
}

# Nome breve di una fonte scartata, per l'etichetta "(nome fuori intervallo)".
DISCARDED_LABELS = {
    DateSource.EXIF: "EXIF",
    DateSource.VIDEO_META: "metadati video",
    DateSource.FILENAME: "nome",
    DateSource.MTIME: "data modifica",
}

ACTION_LABELS = {
    DupAction.SKIP: "Salta",
    DupAction.MOVE: "Sposta in duplicati",
    DupAction.KEEP: "Tieni entrambi",
    DupAction.DELETE: "Elimina definitivamente",
}

MODE_LABELS = {"organize": "Riordina", "duplicates": "Solo duplicati"}


def available_actions(mode: str) -> List[DupAction]:
    """Azioni sui duplicati offerte all'utente in ciascuna modalità (la prima è il default)."""
    if mode == MODE_DUPLICATES:
        return [DupAction.MOVE, DupAction.DELETE]
    return [DupAction.MOVE, DupAction.SKIP, DupAction.KEEP, DupAction.DELETE]


@dataclass
class Row:
    """Riga dell'anteprima: valori per colonna, tag di stile e voce di origine."""

    values: Tuple[str, ...]
    tags: Tuple[str, ...]
    entry: PlanEntry


def source_label(entry: PlanEntry) -> str:
    """Testo di "Fonte data", con le fonti scartate: "Data modifica (nome fuori intervallo)"."""
    text = SOURCE_LABELS[entry.date_source]
    if entry.discarded_sources:
        names = ", ".join(DISCARDED_LABELS[s] for s in entry.discarded_sources)
        text += f" ({names} fuori intervallo)"
    return text


def filter_rows(rows: List[Row], only_suspicious: bool = False) -> List[Tuple[int, Row]]:
    """Righe da mostrare con il loro indice in `plan.entries` (che è l'iid del Treeview).

    Con `only_suspicious` restano solo le righe con la data sospetta; l'indice resta quello
    originale, così il menu contestuale trova sempre `plan.entries[int(iid)]`.
    """
    return [(index, row) for index, row in enumerate(rows)
            if not only_suspicious or "sospetta" in row.tags]


def status_label(entry: PlanEntry) -> str:
    """Testo dello stato della voce (cosa succederà)."""
    if entry.status is EntryStatus.SKIP_DUPLICATE:
        return "Salta (duplicato)"
    if entry.status is EntryStatus.IN_PLACE:
        return "Già a posto"
    if entry.status is EntryStatus.DELETE:
        return "Elimina definitivamente"
    if entry.status is EntryStatus.KEPT:
        return "Resta (sidecar non eliminato)"
    if entry.target and entry.target.parent.name == "duplicati":
        return "Sposta in duplicati"
    return "Sposta" if entry.role == ROLE_MAIN else "Sposta (sidecar)"


def relative_path(path, *roots) -> str:
    """Percorso relativo alla prima radice che lo contiene (`.` se è la radice stessa).

    Se nessuna radice lo contiene (es. un originale fuori da origine e destinazione)
    resta assoluto.
    """
    for root in roots:
        try:
            return str(path.relative_to(root))
        except ValueError:
            continue
    return str(path)


def duplicate_indices(plan: Plan, only_suspicious: bool = False) -> List[int]:
    """Indici (in `plan.entries`) delle righe duplicate principali, rispettando il filtro."""
    visibili = {index for index, _ in filter_rows(format_rows(plan), only_suspicious)}
    return [i for i, e in enumerate(plan.entries)
            if e.is_duplicate and e.role == "main" and i in visibili]


def step_index(indices: List[int], current: Optional[int], step: int) -> Optional[int]:
    """Indice successivo (+1) o precedente (-1) nell'elenco, senza ciclare.

    Se `current` non è nell'elenco (filtro cambiato) si parte dal primo o dall'ultimo.
    Restituisce None se l'elenco è vuoto o si è alla fine.
    """
    if not indices:
        return None
    if current not in indices:
        return indices[0] if step > 0 else indices[-1]
    pos = indices.index(current) + step
    return indices[pos] if 0 <= pos < len(indices) else None


def file_info_lines(path, size: int, date_text: str, resolution: str, *roots) -> List[str]:
    """Righe di testo sotto la miniatura: percorso relativo, nome, dimensione, data, risoluzione."""
    path = Path(path)
    rel = relative_path(path.parent, *roots)
    return [f"Percorso: {rel}", f"File: {path.name}", f"Dimensione: {format_size(size)}",
            f"Data: {date_text}", f"Risoluzione: {resolution or 'n/d'}"]


def action_sentence(entry: PlanEntry) -> str:
    """Frase chiara sull'azione prevista per la copia (duplicato)."""
    if entry.status == EntryStatus.DELETE:
        return "Azione prevista: la copia verrà ELIMINATA definitivamente."
    if entry.status in (EntryStatus.SKIP_DUPLICATE, EntryStatus.IN_PLACE):
        return "Azione prevista: la copia resta dov'è."
    if entry.target is not None:
        return f"Azione prevista: la copia verrà spostata in {entry.target}"
    return "Azione prevista: nessuna."


def format_rows(plan: Plan) -> List[Row]:
    """Una riga per ogni voce del piano; le colonne sono quelle di `COLUMNS`.

    I percorsi sono relativi: gli originali alla cartella di origine, i nuovi alla
    destinazione (`.` = la cartella stessa).

    Tag: `dup` per i duplicati, `senzadata` per i file senza data, `sospetta` per le date
    sospette, `elimina` per i file che verranno eliminati.
    """
    rows: List[Row] = []
    for entry in plan.entries:
        tags = []
        if entry.is_duplicate:
            tags.append("dup")
        if entry.no_date:
            tags.append("senzadata")
        if entry.suspicious:
            tags.append("sospetta")
        if entry.status is EntryStatus.DELETE:
            tags.append("elimina")
        dup_text = ""
        if entry.is_duplicate:
            action = effective_action(_main_of(plan, entry), plan)
            original = relative_path(entry.duplicate_of, plan.source_root, plan.dest_root)
            dup_text = f"Sì, di {original} ({ACTION_LABELS[action]})"
        values = (
            relative_path(entry.source.parent, plan.source_root),
            entry.source.name,
            relative_path(entry.target.parent, plan.dest_root) if entry.target else "-",
            entry.target.name if entry.target else "-",
            source_label(entry),
            dup_text,
            status_label(entry),
        )
        rows.append(Row(values, tuple(tags), entry))
    return rows


def _main_of(plan: Plan, entry: PlanEntry) -> PlanEntry:
    """Il file principale del gruppo di `entry`."""
    for candidate in plan.entries:
        if candidate.group_id == entry.group_id and candidate.role == ROLE_MAIN:
            return candidate
    return entry


def format_size(size: int) -> str:
    """Dimensione leggibile (B, KB, MB, GB, TB, base 1024)."""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def format_count(number: int) -> str:
    """Intero con il punto come separatore delle migliaia (1240 -> "1.240")."""
    return f"{number:,}".replace(",", ".")


def _decimal(value: float, digits: int = 1) -> str:
    """Numero con la virgola decimale."""
    return f"{value:.{digits}f}".replace(".", ",")


def format_size_pair(done: int, total: int) -> str:
    """Due dimensioni nell'unità del totale: "3,2 / 8,8 GB"."""
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while index < len(units) - 1 and total >= 1024 ** (index + 1):
        index += 1
    scale = 1024 ** index
    if index == 0:
        return f"{done} / {total} B"
    return f"{_decimal(done / scale)} / {_decimal(total / scale)} {units[index]}"


def format_rate(bytes_per_second: float) -> str:
    """Velocità leggibile: "41 MB/s", "8,5 MB/s", "300 KB/s"."""
    mega = bytes_per_second / (1024 * 1024)
    if mega >= 10:
        return f"{round(mega)} MB/s"
    if mega >= 1:
        return f"{_decimal(mega)} MB/s"
    return f"{round(bytes_per_second / 1024)} KB/s"


def format_eta(seconds: float) -> str:
    """Tempo residuo approssimato: "~45 s" (multipli di 5), "~2 min", "~1 h 05 min"."""
    if seconds < 60:
        return f"~{max(5, int(round(seconds / 5.0)) * 5)} s"
    minutes = int(math.ceil(seconds / 60.0))
    if minutes < 60:
        return f"~{minutes} min"
    return f"~{minutes // 60} h {minutes % 60:02d} min"


class RateEstimator:
    """Velocità (media mobile esponenziale) e tempo residuo dai byte letti.

    Non restituisce nulla finché non ci sono dati sufficienti (almeno 5 s di fase e
    l'1% dei byte), così la stima non salta; riparte da zero a ogni cambio di fase.
    """
    ALPHA = 0.2
    MIN_ELAPSED = 5.0
    MIN_FRACTION = 0.01
    MIN_STEP = 0.5

    def __init__(self):
        self._phase: Optional[Tuple[str, int]] = None
        self._last_t = 0.0
        self._last_bytes = 0
        self._rate: Optional[float] = None

    def update(self, event: ProgressEvent) -> Optional[Tuple[float, float]]:
        """Aggiorna con l'evento; restituisce (byte/s, secondi residui) o None."""
        phase = (event.phase, event.phase_index)
        if phase != self._phase:
            self._phase = phase
            self._last_t, self._last_bytes, self._rate = event.elapsed, event.bytes_done, None
            return None
        step = event.elapsed - self._last_t
        if step >= self.MIN_STEP:
            instant = (event.bytes_done - self._last_bytes) / step
            self._rate = (instant if self._rate is None
                          else self.ALPHA * instant + (1 - self.ALPHA) * self._rate)
            self._last_t, self._last_bytes = event.elapsed, event.bytes_done
        if (event.bytes_total <= 0 or self._rate is None or self._rate <= 0
                or event.elapsed < self.MIN_ELAPSED
                or event.bytes_done < self.MIN_FRACTION * event.bytes_total):
            return None
        return self._rate, max(0.0, (event.bytes_total - event.bytes_done) / self._rate)


def progress_fraction(event: ProgressEvent) -> float:
    """Frazione completata (0..1): a byte nella fase di hash, altrimenti per file."""
    if event.bytes_total > 0:
        return min(1.0, event.bytes_done / event.bytes_total)
    if event.total > 0:
        return min(1.0, event.done / event.total)
    return 0.0


def status_text(event: ProgressEvent, estimator: Optional[RateEstimator] = None) -> str:
    """Testo sotto la barra: fase, contatori e (per l'hash) GB, MB/s e tempo residuo."""
    label = f"{event.phase} {event.phase_index}/{event.phase_count}"
    if event.total == 0:
        return f"{label}…"
    parts = [f"{format_count(event.done)} / {format_count(event.total)}"
             + (" file" if event.phase == PHASE_HASH else "")]
    if event.phase == PHASE_HASH and event.bytes_total > 0:
        parts.append(format_size_pair(min(event.bytes_done, event.bytes_total),
                                      event.bytes_total))
        estimate = estimator.update(event) if estimator is not None else None
        if estimate is not None:
            parts.append(format_rate(estimate[0]))
            parts.append(format_eta(estimate[1]))
    elif event.path is not None:
        parts.append(str(event.path))
    return f"{label}: " + " · ".join(parts)


def summary_text(counts: dict) -> str:
    """Riepilogo su una riga (spostati, saltati, duplicati, senza data, errori).

    Se ci sono eliminazioni aggiunge file eliminati e spazio recuperato; se ci sono date
    sospette aggiunge `Sospette: N`.
    """
    text = (f"Spostati: {counts.get('spostati', 0)} | Saltati: {counts.get('saltati', 0)} | "
            f"Duplicati: {counts.get('duplicati', 0)} | Senza data: {counts.get('senza_data', 0)} | "
            f"Errori: {counts.get('errori', 0)}")
    if counts.get("eliminati", 0):
        text += (f" | Eliminati: {counts['eliminati']} "
                 f"(spazio: {format_size(counts.get('spazio', 0))})")
    if counts.get("sospette", 0):
        text += f" | Sospette: {counts['sospette']}"
    return text
