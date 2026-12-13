# Stato corrente

Versione 1 implementata: nucleo, CLI, GUI, test, modalità "solo duplicati". Ultimo aggiornamento: 2026-12-13 (backlog riorganizzato).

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

## Prossimi passi (backlog, in ordine di priorità)

### Prestazioni
- **Cache degli hash su disco (SQLite).** Ogni operazione ricontrolla tutto, e sull'archivio reale (4081 file, 8,8 GB, USB) l'hash costa ~250 s in Riordina e ~52 s in Solo duplicati: con la cache i giri successivi scendono a pochi secondi. Scelta: SQLite (`sqlite3` della libreria standard, nessuna dipendenza, transazioni, ricerche puntuali su indice). Scartati: DuckDB (pensato per analisi su colonne, dipendenza pesante, poco adatto a molte letture/scritture singole) e Polars + CSV (nessun indice né transazioni, riscrittura dell'intero file a ogni aggiornamento).
  - Chiave: percorso (relativo alla radice), dimensione, `mtime_ns`; se uno cambia l'hash si ricalcola. Si innesta in `HashCache` (stessa interfaccia `hasher(path)`), scrittura a lotti.
  - Da decidere: dove tenerla. Proposta `<radice>/.fileorganizer/hash_cache.sqlite3`: viaggia con il disco USB e funziona anche se cambia il punto di mount (percorsi relativi). Alternativa `~/.cache/fileorganizer/`.
  - Regola di sicurezza: la cache **non** viene mai usata per la verifica prima dell'eliminazione (resta il confronto byte per byte); se il database è illeggibile o corrotto si ignora e si ricalcola.
- **Hash solo dove serve in Riordina.** Oggi calcola l'hash di tutti i file principali; basterebbe farlo solo per quelli che condividono la dimensione con un altro (come in Solo duplicati). Attenzione: `PlanEntry.hash` finisce nel log per ogni spostamento, quindi va calcolato in modo pigro solo quando serve.

### Avanzamento e anteprima
- **Avanzamento più chiaro.** Causa dell'attesa muta: la barra copre solo la fase "date/raggruppamento"; poi parte il calcolo degli hash (la parte più lunga) senza alcun avanzamento, e la barra resta piena senza dire cosa succede. Servono fasi con nome ("Scansione", "Date", "Hash", "Confronto"), una barra per ogni fase con contatore e, se possibile, una stima del tempo residuo. Vale per anteprima ed esecuzione.
- **Filtro e log meno rumorosi.** I file "Già a posto" (4081 nel tuo archivio) riempiono la tabella e finiscono tutti in `skipped` nel log. Proposta: casella "Nascondi già a posto" nella tabella e non registrare nel log le voci `in_place` (tenere solo duplicati saltati, sidecar lasciati, errori).
- **Anteprima grafica dei duplicati.** Miniature affiancate dell'originale e della copia (dimensione, data, percorso) prima di spostare o eliminare. Tkinter legge PNG/GIF ma non JPEG: serve una dipendenza per le miniature (Pillow) oppure `ffmpeg` già richiesto; da decidere insieme al confronto per somiglianza.

### Sicurezza
- **Quarantena opzionale** (`.fileorganizer/quarantena/`, svuotamento manuale) come alternativa all'eliminazione definitiva: renderebbe annullabili anche le eliminazioni. La cancellazione vera resta disponibile.
- **Controlli prima di eseguire:** spazio libero, destinazione scrivibile, disco rimosso a metà operazione.
- **Annullare un log specifico** da un elenco delle operazioni, non solo l'ultima.

### Funzioni nuove
- **File uguali ma di risoluzioni diverse:** oggi i duplicati sono solo identici al byte (SHA-256). Serve un confronto per somiglianza (hash percettivo, es. Pillow + imagehash) come opzione separata, con soglia regolabile, anteprima affiancata e solo segnalazione (nessuno spostamento automatico). Da decidere: quale tenere (es. la risoluzione maggiore) e dipendenze accettate. Video esclusi.
- **Altre fonti di data:** nomi tipici di WhatsApp e screenshot, JSON di Google Takeout, fuso orario; supporto HEIC (EXIF) se i file reali non vengono letti.
- **Modalità "copia"** oltre a "sposta", utile con destinazione su un altro disco, con verifica dell'hash dopo la copia.

### Qualità e distribuzione
- **`pyproject.toml` con un comando `fileorganizer`.** Senza argomenti apre la GUI (come oggi `python -m fileorganizer`), con argomenti usa la CLI. Installabile con pip nel venv. (Interpretazione da confermare: "salvo che lanci la GUI".)
- **Test su un filesystem che non distingue maiuscole e minuscole** (exFAT/FAT/NTFS), per non ripetere il bug `.JPG`/`.jpg`: immagine loop-mount o filesystem FAT di prova, oppure un livello di astrazione che simuli il comportamento nei test.
- **CI su GitHub:** pytest, ruff e un test della GUI sotto `xvfb`.
- **Ricordare cartelle e opzioni scelte** in un piccolo file di configurazione.

### Da verificare a mano
- Eseguire `packaging/install-launcher.sh` su MX Linux per l'icona nel menu e controllare che compaia.
- Prova manuale della GUI su MX Linux e correzioni.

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
