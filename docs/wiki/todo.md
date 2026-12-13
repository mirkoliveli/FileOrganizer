# Stato corrente

Versione 1 implementata: nucleo, CLI, GUI, test, modalità "solo duplicati". Ultimo aggiornamento: 2026-12-13.

## Verificato
- `.venv/bin/pytest -q`: 140 test passati su WSL (vedi `.agents/tasks/impl/results.md` per la v1).
- Date: EXIF su JPEG reale costruito nel test (`DateTimeOriginal` batte `CreateDate`), ffprobe simulato, nomi file, mtime, priorità della cascata.
- Piano: nomi con collisione (giorno, giorno+ora, contatore), `senza_data`, sidecar, duplicati per hash (origine e destinazione), tre azioni più override, determinismo, dry-run senza modifiche.
- Esecuzione: log completo, pulizia cartelle vuote (file spazzatura, annidate, cartelle protette), nessuna sovrascrittura, cancel senza dividere i gruppi.
- Annullamento: round trip (stato iniziale identico, cartelle vuote incluse), dopo cancel, file mancante, originale occupato, doppio undo rifiutato.
- CLI: dry-run, organize, undo, codici di uscita. Eseguita a mano una volta su un albero temporaneo.
- GUI: import senza Tkinter, `main()` senza Tkinter/display (messaggio e codice 1), righe dell'anteprima.
- Solo duplicati: tutte le cartelle gestite analizzate; scelta dell'originale (fuori da `duplicati/`, data, nome corto); sposta + undo identico; elimina con log completo, sidecar intatti, cartelle vuote rimosse; eliminazione rifiutata se il contenuto cambia o l'originale sparisce dopo l'anteprima (test verificati anche togliendo le protezioni); hard link, link simbolici e file vuoti esclusi; CLI (`--dry-run`, parola `ELIMINA`, `--yes`).
- Log reale 20261213_113841: 214 duplicati su 214 identici byte per byte al loro originale; i 84 errori erano collisioni `.JPG`/`.jpg` su exFAT (corretto).
- Simulazione di sola lettura (nessuna modifica) su `/media/mirko/INTENSO/Mirko/Immagini/ovololliphone` (4081 file, 8,8 GB): Riordina completo e Solo duplicati non spostano nulla (4081 "già a posto", 214 duplicati tutti già in `duplicati/`). Ha anche fatto emergere il caso Live Photo (corretto).
- GUI su display reale (WSLg), provata via script: menu Operazione, azioni per modalità, anteprima di eliminazione con tag, pulsanti.

## Non verificato
- GUI a mano da un utente (menu contestuale, dialoghi di conferma, barra di avanzamento): lo script ha coperto solo costruzione, cambio modalità e anteprima. Da provare su MX Linux.
- Eliminazione reale sul disco exFAT (`/media/mirko/INTENSO`): provata solo su cartelle temporanee. Consigliato un primo giro con `--action move` o su una copia.
- `ffprobe` reale (simulato nei test), file HEIC e RAW reali (EXIF solo su JPEG costruito a mano).
- Esecuzione su MX Linux.

## Revisione della GUI rispetto a SPEC.md
- [x] Origine obbligatoria: "Anteprima" disabilitata senza origine.
- [x] Destinazione opzionale: vuota = origine (`resolve_dest`), con suggerimento nel campo.
- [x] Anteprima obbligatoria: "Esegui" disabilitato senza piano; cambiare percorsi invalida il piano; conferma prima di spostare.
- [x] Tabella da/a, fonte data, duplicato, stato; evidenza di duplicati e senza data.
- [x] Azione globale sui duplicati e override per riga (menu contestuale).
- [x] Barra di avanzamento e pulsante "Interrompi" abilitato durante anteprima ed esecuzione.
- [x] "Annulla ultima operazione" sempre visibile, abilitato quando c'è un log annullabile.
- [x] Riepilogo finale (spostati, saltati, duplicati, senza data, errori).
- [x] I thread non toccano i widget (solo coda messaggi).

## Prossimi passi
- Eseguire `packaging/install-launcher.sh` su MX Linux per l'icona nel menu e controllare che compaia.
- Gestire file uguali ma di risoluzioni diverse: oggi i duplicati sono solo identici al byte (SHA-256). Serve un confronto per somiglianza (hash percettivo, es. Pillow + imagehash) come opzione separata, con soglia regolabile, anteprima affiancata e solo segnalazione (nessuno spostamento automatico). Da decidere: quale tenere (es. la risoluzione maggiore) e dipendenze accettate. Video esclusi.
- Prova manuale della GUI su MX Linux e correzioni.
- Eventuale supporto HEIC (EXIF) se i file reali non vengono letti.


## Corretto
- Collisioni di nome che differiscono solo per maiuscole/minuscole (`.JPG` vs `.jpg`) su exFAT/FAT/NTFS: 84 errori "destinazione già esistente" nel log 20261213_113841 (nessun file perso, restano al loro posto). `planner._reserve` ora confronta i percorsi con `casefold()`; test di regressione in `tests/test_planner.py`.
- Pulsante "Interrompi" attivo anche durante l'anteprima (`build_plan(cancel_event=...)`).

## Fatto: modalità "Solo duplicati"
- [x] Scansione dei soli duplicati (menu "Operazione": Riordina / Solo duplicati; CLI `duplicates`).
- [x] Possibilità di cancellare i duplicati (definitiva, doppia conferma, verifica byte a byte, tutto nel log).
- [x] Duplicati: azione predefinita "sposta in duplicati" (Salta resta disponibile in Riordina).
- [x] "Elimina definitivamente" anche in Riordina.
- [x] Riordino a scansione completa: ogni azione ricontrolla TUTTO (anche `YYYY_MM`, `senza_data`, `duplicati`).
- [x] Icona (SVG + PNG, finestra Tk, lanciatore per il menu).
