# Stato corrente

Versione 1 implementata: nucleo, CLI, GUI, test. Ultimo aggiornamento: 2026-12-11.

## Verificato
- `.venv/bin/pytest -q`: 101 test passati su WSL senza display (vedi `.agents/tasks/impl/results.md`).
- Date: EXIF su JPEG reale costruito nel test (`DateTimeOriginal` batte `CreateDate`), ffprobe simulato, nomi file, mtime, priorità della cascata.
- Piano: nomi con collisione (giorno, giorno+ora, contatore), `senza_data`, sidecar, duplicati per hash (origine e destinazione), tre azioni più override, determinismo, dry-run senza modifiche.
- Esecuzione: log completo, pulizia cartelle vuote (file spazzatura, annidate, cartelle protette), nessuna sovrascrittura, cancel senza dividere i gruppi.
- Annullamento: round trip (stato iniziale identico, cartelle vuote incluse), dopo cancel, file mancante, originale occupato, doppio undo rifiutato.
- CLI: dry-run, organize, undo, codici di uscita. Eseguita a mano una volta su un albero temporaneo.
- GUI: import senza Tkinter, `main()` senza Tkinter/display (messaggio e codice 1), righe dell'anteprima.

## Non verificato
- GUI con display reale (costruzione widget, menu contestuale, barra di avanzamento, dialoghi): da provare su MX Linux.
- `ffprobe` reale (simulato nei test), file HEIC e RAW reali (EXIF solo su JPEG costruito a mano).
- Esecuzione su MX Linux.

## Revisione della GUI rispetto a SPEC.md
- [x] Origine obbligatoria: "Anteprima" disabilitata senza origine.
- [x] Destinazione opzionale: vuota = origine (`resolve_dest`), con suggerimento nel campo.
- [x] Anteprima obbligatoria: "Esegui" disabilitato senza piano; cambiare percorsi invalida il piano; conferma prima di spostare.
- [x] Tabella da/a, fonte data, duplicato, stato; evidenza di duplicati e senza data.
- [x] Azione globale sui duplicati e override per riga (menu contestuale).
- [x] Barra di avanzamento e pulsante "Annulla" abilitato solo durante l'esecuzione.
- [x] "Annulla ultima operazione" sempre visibile, abilitato quando c'è un log annullabile.
- [x] Riepilogo finale (spostati, saltati, duplicati, senza data, errori).
- [x] I thread non toccano i widget (solo coda messaggi).

## Prossimi passi
- Prova manuale della GUI su MX Linux e correzioni.
- Eventuale supporto HEIC (EXIF) se i file reali non vengono letti.
