# CONTEXT: FileOrganizer

Ordina foto/video in `<dest>/YYYY_MM/YYYY_MM_DD.ext` dalla data di scatto. Spec: `SPEC.md` (fonte di verità). Wiki: `docs/wiki/index.md`.

## Stack
- Python 3, Tkinter (GUI, solo su MX Linux), `exifread==3.5.1`, `Pillow==13.0.0` (solo miniature), `ffprobe`/`ffmpeg` via subprocess. Test: `pytest==9.2.0`.
- Ambiente: `.venv/` (percorsi espliciti `.venv/bin/...`). Sviluppo su WSL2 senza display.

## Struttura
- `main.py`: vecchio script per estensione. NON modificare né rimuovere.
- `fileorganizer/`: `formats`, `models`, `scanner`, `fsutil`, `dates`, `progress`, `hashing`, `hashstore`, `planner`, `dedupe`, `executor`, `journal`, `undo`, `viewmodel`, `thumbnails`, `cli`, `gui`, `__main__`.
- `tests/`: pytest (nucleo, CLI, viewmodel/import GUI).

## Comandi
- Test: `.venv/bin/pytest -q`
- GUI: `.venv/bin/python -m fileorganizer`; CLI: `... -m fileorganizer organize|duplicates|undo ...`

## Dati chiave
- Piano: `Plan` / `PlanEntry` (gruppo = principale + sidecar, `group_id`). `finalize(plan)` assegna i target ed è rieseguibile.
- Log JSON `version 1` in `<dest>/.fileorganizer/log_<YYYYMMDD_HHMMSS>.json` (schema in `docs/wiki/architecture.md`).
- Cancel: `threading.Event` controllato prima di ogni gruppo (e, nell'anteprima, a ogni blocco da 1 MiB durante l'hash); file già spostati restano e sono nel log (`status: cancelled`).

## Decisioni
- `exifread` (non Pillow): puro Python, legge RAW/TIFF; HEIC non garantito (ripiega su nome/mtime).
- Duplicati: default `move` (in `duplicati/`); hash SHA-256 solo dove serve (`hashing.hash_shared_sizes`: dimensione condivisa con un altro candidato); `moves[].hash` può essere null.
- Modalità "solo duplicati" (`dedupe.py`, `Plan.mode`): analizza tutto l'albero, originale = fuori da `duplicati/` > data più vecchia > nome più corto; azioni sposta/elimina; l'eliminazione ricontrolla byte per byte (`executor._delete_verified`) e non è annullabile.
- Ogni operazione (riordino e solo duplicati) scansiona TUTTO l'albero (`scan(..., include_managed=True)`); i file già al posto sono `IN_PLACE`. Originale in riordino: `planner._keeper_key` (non in `duplicati/`, meglio già ordinato, poi percorso).
- "Elimina" duplicati disponibile in entrambe le operazioni; in riordino viene dopo gli spostamenti e l'originale si cerca col nuovo percorso (`moved_to`).
- Cache hash SQLite in `<radice>/.fileorganizer/hash_cache.sqlite3` (percorsi relativi, per radice, a lotti, errori ignorati con avviso); mai usata da `_delete_verified`. Nessun hash in parallelo (dischi meccanici).
- Avanzamento: `progress.ProgressEvent` + `PhaseTracker`, una callback per anteprime, esecuzione e undo; fasi con nome, hash a byte; testi in `viewmodel`; CLI su stderr solo se tty.
- Icona: `fileorganizer/assets/` (SVG + PNG); lanciatore: `packaging/install-launcher.sh`.
- Collisioni di nome confrontate con `casefold()` (exFAT/FAT/NTFS non distinguono maiuscole).
- Date: mai nel futuro (ora + 1 giorno, `clock` iniettabile in `DateResolver`); minimo 1971 (le date precedenti sono scartate in silenzio); intervallo utente facoltativo `--min-year`/`--max-year` (fuori intervallo = si passa alla fonte successiva, `PlanEntry.discarded_sources`). Sospette: `planner.mark_suspicious` (`PlanEntry.suspicious`; con intervallo = fonte scartata; senza = fuori [P2-2, P98+2] con almeno 50 principali datati).
- Anteprima grafica duplicati: `thumbnails.py` senza Tk (Pillow per immagini con `draft` JPEG ed `exif_transpose`, ffmpeg solo per i video, `ThumbnailCache` LRU); `gui.PreviewWindow` con un thread worker e la coda messaggi esistente.
- Dettaglio e date: `docs/wiki/roadmap.md`.

## Stato
- Nucleo, CLI, GUI e test completati (233 test); controllo date e anteprima grafica implementati ma non ancora commessi né provati con display reale (verifica in corso); prova a mano su MX Linux da fare. Dettagli: `docs/wiki/todo.md`.
