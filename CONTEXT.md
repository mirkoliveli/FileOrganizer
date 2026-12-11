# CONTEXT: FileOrganizer

Ordina foto/video in `<dest>/YYYY_MM/YYYY_MM_DD.ext` dalla data di scatto. Spec: `SPEC.md` (fonte di verità). Wiki: `docs/wiki/index.md`.

## Stack
- Python 3, Tkinter (GUI, solo su MX Linux), `exifread==3.5.1`, `ffprobe` via subprocess. Test: `pytest==9.2.0`.
- Ambiente: `.venv/` (percorsi espliciti `.venv/bin/...`). Sviluppo su WSL2 senza display.

## Struttura
- `main.py`: vecchio script per estensione. NON modificare né rimuovere.
- `fileorganizer/`: `formats`, `models`, `scanner`, `fsutil`, `dates`, `hashing`, `planner`, `executor`, `journal`, `undo`, `viewmodel`, `cli`, `gui`, `__main__`.
- `tests/`: pytest (nucleo, CLI, viewmodel/import GUI).

## Comandi
- Test: `.venv/bin/pytest -q`
- GUI: `.venv/bin/python -m fileorganizer`; CLI: `... -m fileorganizer organize|undo ...`

## Dati chiave
- Piano: `Plan` / `PlanEntry` (gruppo = principale + sidecar, `group_id`). `finalize(plan)` assegna i target ed è rieseguibile.
- Log JSON `version 1` in `<dest>/.fileorganizer/log_<YYYYMMDD_HHMMSS>.json` (schema in `docs/wiki/architecture.md`).
- Cancel: `threading.Event` controllato prima di ogni gruppo; file già spostati restano e sono nel log (`status: cancelled`).

## Decisioni
- `exifread` (non Pillow): puro Python, legge RAW/TIFF; HEIC non garantito (ripiega su nome/mtime).
- Duplicati: default `skip`; hash SHA-256 di tutti i file principali.
- Anni validi 1971-2100.
- Dettaglio e date: `docs/wiki/roadmap.md`.

## Stato
- Nucleo, CLI, GUI e test completati; GUI non provata con display reale (da provare su MX Linux). Dettagli: `docs/wiki/todo.md`.
