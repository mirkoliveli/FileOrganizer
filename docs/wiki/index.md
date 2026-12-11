# FileOrganizer: documentazione

Ordina foto e video in `ANNO_MESE/AAAA_MM_DD.ext` in base alla data di scatto, con anteprima obbligatoria, log e annullamento.

## Pagine
- [architecture.md](architecture.md): moduli, flussi, formato del log, gestione dell'annullamento.
- [todo.md](todo.md): stato corrente, cosa è verificato e cosa no.
- [roadmap.md](roadmap.md): storico delle decisioni (append-only).
- [network-security.md](network-security.md): non applicabile (nessuna rete).

## Stack
Python 3, Tkinter, `exifread`, `ffprobe` (pacchetto `ffmpeg`), pytest.

## Struttura del repository
- `fileorganizer/`: nucleo (senza Tkinter), CLI e GUI.
- `tests/`: test automatici.
- `main.py`: vecchio script, conservato.
- `SPEC.md`: specifiche. `README.md`: installazione e uso. `CONTEXT.md`: sintesi tecnica.

## Dove va cosa
- Come funziona ora: `architecture.md`. Stato e prossimi passi: `todo.md`. Decisioni datate: `roadmap.md`. Uso: `README.md`.
