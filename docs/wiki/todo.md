# Stato corrente

Versione 1 implementata: nucleo, CLI, GUI, test, modalità "solo duplicati". Ultimo aggiornamento: 2026-12-15 (controllo delle date e anteprima grafica dei duplicati implementati).

## Verificato
- `.venv/bin/pytest -q`: 233 test passati su WSL (vedi `.agents/tasks/impl/results.md` per la v1).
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

- Hash solo dove serve (Riordina e Solo duplicati, stessa regola), cache SQLite (hit/miss, invalidazione per dimensione e `mtime_ns`, percorsi relativi dopo lo spostamento della cartella, database corrotto/bloccato/sola lettura, flush su interruzione, uso da un altro thread, riga falsificata che non può causare un'eliminazione), interruzione a ogni blocco, eventi di avanzamento (fasi, numerazione, byte), testo e stima (`viewmodel`), CLI su stderr solo con terminale.

## Non verificato
- GUI con avanzamento a fasi su display reale: provata via script su `DISPLAY=:0.0` (WSLg); resta da provare a mano da un utente.
- Controllo date e anteprima grafica: 234 test; GUI provata su `DISPLAY=:0.0` con schermate (campi anni con errore chiaro che blocca l'anteprima, tag `sospetta`, filtro "Solo date sospette", finestra affiancata con JPEG, PNG, video e file corrotto = segnaposto, frecce, Esc, pulsanti azione). Sull'archivio reale RN9Pro (solo piano, ~8500 voci): con 2020-2024 9 sospette, con intervallo assente 5; gli 8 video `VID_` con anni 1984-2071 prendono la data dall'mtime (2021-2022) con intervallo, i 4 con anni 2030-2071 non sono più accettati nemmeno senza intervallo; l'immagine con EXIF 2015 ripiega sull'mtime; l'immagine con EXIF 2009 non è stata ritrovata. La cache `.fileorganizer/hash_cache.sqlite3` nell'archivio può essere stata aggiornata. Resta da provare a mano da un utente.
- Misurato sull'archivio USB reale (4081 file, 8,8 GB, exFAT): Riordina a freddo 91-125 s (prima ~250 s), a caldo 28-38 s (il resto è lettura delle date EXIF/ffprobe, cache date rimandata); Solo duplicati a freddo 54 s (prima ~52 s: nessun guadagno, il costo resta la lettura dei file con dimensione condivisa), a caldo 5,5 s. Risultati identici tra i giri (214 duplicati, 0 spostamenti).
- GUI a mano da un utente (menu contestuale, dialoghi di conferma, barra di avanzamento): lo script ha coperto solo costruzione, cambio modalità e anteprima. Da provare su MX Linux.
- Eliminazione reale sul disco exFAT (`/media/mirko/INTENSO`): provata solo su cartelle temporanee. Consigliato un primo giro con `--action move` o su una copia.
- `ffprobe` reale (simulato nei test), file HEIC e RAW reali (EXIF solo su JPEG costruito a mano).
- Esecuzione su MX Linux.

## Revisione della GUI rispetto a SPEC.md
- [x] Origine obbligatoria: "Anteprima" disabilitata senza origine.
- [x] Destinazione opzionale: vuota = origine (`resolve_dest`), con suggerimento nel campo.
- [x] Anteprima obbligatoria: "Esegui" disabilitato senza piano; cambiare percorsi invalida il piano; conferma prima di spostare.
- [x] Tabella a 7 colonne (percorso e filename originali e nuovi, percorsi relativi), fonte data, duplicato, stato; evidenza di duplicati e senza data.
- [x] Azione globale sui duplicati e override per riga (menu contestuale).
- [x] Barra di avanzamento e pulsante "Interrompi" abilitato durante anteprima ed esecuzione.
- [x] "Annulla ultima operazione" sempre visibile, abilitato quando c'è un log annullabile.
- [x] Riepilogo finale (spostati, saltati, duplicati, senza data, errori).
- [x] I thread non toccano i widget (solo coda messaggi).

## Prossimi passi (backlog, in ordine di priorità)

### Anteprima e log
- **Filtro e log meno rumorosi.** I file "Già a posto" (4081 nel tuo archivio) riempiono la tabella e finiscono tutti in `skipped` nel log. Proposta: casella "Nascondi già a posto" nella tabella e non registrare nel log le voci `in_place` (tenere solo duplicati saltati, sidecar lasciati, errori).

### Sicurezza
- **Quarantena opzionale** (`.fileorganizer/quarantena/`, svuotamento manuale) come alternativa all'eliminazione definitiva: renderebbe annullabili anche le eliminazioni. La cancellazione vera resta disponibile.
- **Controlli prima di eseguire:** spazio libero, destinazione scrivibile, disco rimosso a metà operazione.
- **Annullare un log specifico** da un elenco delle operazioni, non solo l'ultima.

### Funzioni nuove
- **File uguali ma di risoluzioni diverse:** oggi i duplicati sono solo identici al byte (SHA-256). Serve un confronto per somiglianza (hash percettivo, es. Pillow + imagehash (Pillow è già in `requirements.txt`)) come opzione separata, con soglia regolabile, anteprima affiancata e solo segnalazione (nessuno spostamento automatico). Da decidere: quale tenere (es. la risoluzione maggiore) e dipendenze accettate. Video esclusi.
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

## Decisioni: cache degli hash e avanzamento (2026-12-13, implementate)
- **"Solo dove serve"**: un file viene letto per l'hash solo se la sua dimensione coincide con quella di almeno un altro candidato (file del piano, `.mov` Live Photo, media già in destinazione); salvo hash valido già in cache. Conseguenza accettata: nel log il campo `hash` dei file con dimensione unica è vuoto (non serve all'annullamento).
- **Cache SQLite** in `<cartella di lavoro>/.fileorganizer/hash_cache.sqlite3`, percorsi relativi, chiave (percorso, dimensione, `mtime_ns`); mai usata per la verifica prima dell'eliminazione (resta il confronto byte per byte); database illeggibile/non scrivibile = si ignora e si ricalcola.
- **Interruzione** controllata a ogni blocco da 1 MiB durante l'hash.
- **Avanzamento a fasi con nome** (Scansione, Date, Hash, Confronto; in esecuzione Spostamento, Verifica ed eliminazione): la barra riparte da zero a ogni fase; per l'hash avanza a byte e il testo mostra file, GB, MB/s e tempo residuo. CLI: stesse fasi su stderr solo se è un terminale.
- **Niente hash in parallelo**: lo script può girare su dischi meccanici, dove più thread peggiorano le prestazioni.

## Note per il futuro (non ora)
- Cache anche per le date (EXIF, `ffprobe`): da rivalutare dopo aver misurato quanto pesano dopo l'ottimizzazione dell'hash.
- Hash in parallelo solo se opzionale e misurato su SSD e su disco meccanico.
- Un confronto parziale (primi/ultimi KB) prima dell'hash completo, se restano molte coppie con la stessa dimensione ma contenuto diverso.

## Fatto: cache degli hash e avanzamento
- [x] Hash solo dove serve (`hashing.hash_shared_sizes`), uguale in Riordina e Solo duplicati; `hash` nel log può essere null.
- [x] Cache SQLite `.fileorganizer/hash_cache.sqlite3` per radice, percorsi relativi, a lotti, tollerante agli errori.
- [x] Interruzione a ogni blocco da 1 MiB durante l'hash.
- [x] Avanzamento a fasi con nome, hash a byte, testo con file/GB/MB/s/tempo residuo; CLI su stderr se terminale.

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

## Fatto: controllo delle date e anteprima grafica (2026-12-15)
- [x] Mai date nel futuro (ora + 1 giorno, per tutte le fonti).
- [x] Intervallo di anni plausibili (`--min-year`/`--max-year`, campi GUI): fuori intervallo = si passa alla fonte successiva; fonti scartate mostrate in "Fonte data".
- [x] Date sospette: tag, filtro "Solo date sospette", `(sospetta)` e `Sospette: N` in CLI.
- [x] Anteprima grafica dei duplicati (`thumbnails.py`, `PreviewWindow`): Pillow per le immagini, ffmpeg solo per i video; `Pillow==13.0.0` in `requirements.txt`.
