"""Formattazione del piano per l'anteprima (GUI e CLI), senza dipendere da Tkinter.

Qui vive tutta la logica di presentazione con rami (etichette, tag di evidenziazione),
così è testabile da terminale; i widget restano un involucro sottile.
"""

from dataclasses import dataclass
from typing import List, Tuple

from .models import (MODE_DUPLICATES, DateSource, DupAction, EntryStatus, Plan, PlanEntry,
                     ROLE_MAIN)
from .planner import effective_action

COLUMNS: Tuple[str, ...] = ("Da", "A", "Fonte data", "Duplicato", "Stato")

SOURCE_LABELS = {
    DateSource.EXIF: "EXIF",
    DateSource.VIDEO_META: "Metadati video",
    DateSource.FILENAME: "Nome file",
    DateSource.MTIME: "Data modifica",
    DateSource.NONE: "Nessuna",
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

    values: Tuple[str, str, str, str, str]
    tags: Tuple[str, ...]
    entry: PlanEntry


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


def format_rows(plan: Plan) -> List[Row]:
    """Una riga per ogni voce del piano; le colonne sono quelle di `COLUMNS`.

    Tag: `dup` per i duplicati, `senzadata` per i file senza data, `elimina` per i file
    che verranno eliminati.
    """
    rows: List[Row] = []
    for entry in plan.entries:
        tags = []
        if entry.is_duplicate:
            tags.append("dup")
        if entry.no_date:
            tags.append("senzadata")
        if entry.status is EntryStatus.DELETE:
            tags.append("elimina")
        dup_text = ""
        if entry.is_duplicate:
            action = effective_action(_main_of(plan, entry), plan)
            dup_text = f"Sì, di {entry.duplicate_of} ({ACTION_LABELS[action]})"
        values = (
            str(entry.source),
            str(entry.target) if entry.target else "-",
            SOURCE_LABELS[entry.date_source],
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


def summary_text(counts: dict) -> str:
    """Riepilogo su una riga (spostati, saltati, duplicati, senza data, errori).

    Se ci sono eliminazioni aggiunge file eliminati e spazio recuperato.
    """
    text = (f"Spostati: {counts.get('spostati', 0)} | Saltati: {counts.get('saltati', 0)} | "
            f"Duplicati: {counts.get('duplicati', 0)} | Senza data: {counts.get('senza_data', 0)} | "
            f"Errori: {counts.get('errori', 0)}")
    if counts.get("eliminati", 0):
        text += (f" | Eliminati: {counts['eliminati']} "
                 f"(spazio: {format_size(counts.get('spazio', 0))})")
    return text
