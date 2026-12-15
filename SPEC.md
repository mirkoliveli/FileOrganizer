# FileOrganizer: specifiche v1

Ordina foto e video in cartelle navigabili in base a quando sono stati scattati.

## Ambiente
- Esecuzione: MX Linux (Debian-based), Python 3, GUI Tkinter (`python3-tk`).
- Sviluppo e test: WSL2 (senza display). Il nucleo logico è indipendente dalla GUI e testabile da terminale.
- Video: `ffprobe` (pacchetto `ffmpeg`). Foto: libreria EXIF leggera (es. `exifread` o `Pillow`).
- `main.py` esistente (spostamento per estensione) NON va modificato né rimosso.

## Struttura di destinazione
`<destinazione>/YYYY_MM/YYYY_MM_DD.ext`

- Destinazione opzionale; se assente coincide con la cartella di origine.
- Collisione di nome: `YYYY_MM/YYYY_MM_DD_HHMMSS.ext`.
- Collisione anche con l'ora: `YYYY_MM_DD_HHMMSS_2.ext`, `_3`, ...
- Mai sovrascrivere un file esistente.
- File senza data determinabile: spostati in `<destinazione>/senza_data/` (nome originale; in caso di collisione suffisso numerico).

## Determinazione della data (cascata)
1. Foto: EXIF `DateTimeOriginal`, poi `CreateDate`.
2. Video: metadati del container (`creation_time`) via ffprobe.
3. Data nel nome file (`IMG_20230415_...`, `PXL_...`, `VID-20230415-...`, `Screenshot_...`).
4. `mtime` del file.
5. Altrimenti: `senza_data`.

Controllo delle date:
- Nessuna fonte può dare una data nel futuro (limite: ora + 1 giorno, orologio iniettabile nei test).
- Intervallo di anni plausibili facoltativo (GUI "Anni plausibili: da/a", CLI `--min-year` / `--max-year`): una data fuori intervallo è scartata e la cascata prosegue con la fonte successiva; le fonti scartate sono registrate nella voce del piano e mostrate in "Fonte data".
- Date sospette: tag `sospetta` e casella "Solo date sospette". Con intervallo: sospetta se almeno una fonte è stata scartata. Senza intervallo: anno fuori da [P2 - 2, P98 + 2] calcolato sui soli principali datati, solo con almeno 50 principali datati. I sidecar ereditano. CLI: `(sospetta)` accanto alla fonte e `Sospette: N` nel riepilogo solo se N > 0.

L'ora è usata così come scritta nel file, senza conversione di fuso orario.
Per ogni file si registra la fonte usata.

## Formati supportati
- Foto: JPG/JPEG, PNG, HEIC, GIF, WEBP, TIFF, RAW (CR2, NEF, ARW, DNG, GPR).
- Video: MP4, MOV, AVI, MKV, 3GP, LRV (proxy GoPro).
- GoPro: i file `.MP4` GoPro sono MP4 standard con metadati regolari. Nessun supporto speciale oltre a `.LRV` e `.GPR`.
- Gli altri file non vengono toccati.
- Estensione preservata; confronto estensioni case-insensitive.

## File sidecar
`.xmp`, `.aae` e il `.MOV` abbinato a un'immagine (Live Photo, stesso nome base) seguono il file principale e ne prendono il nuovo nome (stessa base, propria estensione). La data è quella del file principale.

## Duplicati
- Duplicato = stesso contenuto (hash, es. SHA-256), indipendentemente dal nome. L'hash si calcola solo per i file la cui dimensione coincide con quella di almeno un altro candidato (file da ordinare, `.mov` Live Photo, media già in destinazione); gli hash sono ricordati in una cache su disco (`.fileorganizer/hash_cache.sqlite3`, percorsi relativi) mai usata per la verifica prima dell'eliminazione.
- Gestiti nell'anteprima: colonna "duplicato", azione globale (sposta in `duplicati/` (predefinita) / salta / tieni entrambi) modificabile per singolo file.
- Il confronto avviene anche con i file già presenti nella destinazione.
- Elimina definitivamente: disponibile anche in *Riordina*, con le stesse garanzie di *Solo duplicati* (doppia conferma, verifica byte per byte, sidecar mai eliminati, tutto nel log). Le eliminazioni vengono dopo gli spostamenti: l'originale si cerca dove si trova ora.
- Originale in *Riordina*: mai una copia in `duplicati/`; meglio una già ordinata (`YYYY_MM`, `senza_data`); a parità, il primo per percorso.

## Operazione "Solo duplicati"
Menu **Operazione**: *Riordina* (flusso sopra) oppure *Solo duplicati*, che cerca e gestisce esclusivamente i duplicati, senza rinominare né riordinare.
- Analizza TUTTA la cartella scelta, comprese `YYYY_MM`, `senza_data` e `duplicati`: nessun file resta fuori dal confronto. Non c'è destinazione separata.
- Originale di ogni gruppo: prima chi sta fuori da `duplicati/`, poi la data più vecchia (stessa cascata di date del riordino), poi il nome file più corto. Link simbolici, file vuoti e hard link non sono considerati duplicati.
- Azioni (le stesse di *Riordina*, più sposta/elimina): **sposta in `duplicati/`** (nome attuale, suffisso `_1`, `_2` se occupato; i sidecar seguono) oppure **elimina definitivamente** (senza cestino, non annullabile). Per singolo file si può cambiare con il tasto destro.
- I sidecar (`.xmp`, `.aae`, `.mov` abbinati) non vengono mai eliminati: restano dove sono e l'anteprima lo segnala.
- Eliminazione: anteprima con numero di file e spazio recuperato, doppia conferma; prima di ogni cancellazione si ricontrolla byte per byte che l'originale esista e sia identico; se la verifica fallisce il file resta e l'errore è nel log. Non si elimina mai l'ultima copia.
- Tutto finisce nel log (spostamenti, file eliminati con hash e originale, saltati, errori, cartelle rimosse). Le cartelle rimaste vuote vengono rimosse, comprese quelle gestite; mai la radice.
- Da riga di comando: `duplicates <cartella> --action move|delete [--dry-run] [--yes]` (senza `--yes`, l'eliminazione chiede di digitare `ELIMINA`).

## Flusso (GUI)
1. Selezione cartella origine (obbligatoria) e destinazione (opzionale).
2. Scansione ricorsiva di TUTTA la cartella di origine (anche `YYYY_MM`, `senza_data`, `duplicati`) e calcolo del piano: ogni azione ricontrolla tutto; i file già al posto sono "Già a posto".
2b. L'anteprima mostra fasi con nome (Riordina: 1/4 Scansione, 2/4 Date, 3/4 Hash, 4/4 Confronto; Solo duplicati: 1/3 Scansione, 2/3 Hash, 3/3 Confronto), barra che riparte a ogni fase; nell'hash avanza a byte con file, GB, MB/s e tempo residuo. **Interrompi** agisce a ogni blocco da 1 MiB.
3. **Anteprima obbligatoria**: tabella con 7 colonne (percorso originale, filename originale, percorso nuovo, filename nuovo, fonte della data, duplicato, stato) con percorsi relativi (originali all'origine, nuovi alla destinazione), duplicati, senza data. Nessuno spostamento senza conferma. Anteprima grafica dei duplicati (doppio clic o menu contestuale): finestra con originale e copia affiancati, miniature (Pillow per le immagini, `ffmpeg` solo per i video; segnaposto se non leggibili), dati del file, azione prevista modificabile, navigazione tra le coppie.
4. Esecuzione con barra di avanzamento a fasi (Spostamento, Verifica ed eliminazione) e pulsante **Interrompi** (attivo anche durante l'anteprima; in esecuzione i file già spostati restano al nuovo posto e sono registrati nel log).
5. Rimozione delle cartelle rimaste vuote (ignorando `Thumbs.db`, `.DS_Store` e simili). Mai rimuovere la radice di origine né le cartelle `YYYY_MM` / `senza_data` / `duplicati`.
6. Riepilogo finale: spostati, saltati, duplicati, senza data, errori.

## Log e annullamento
- Ogni esecuzione scrive un log JSON nella destinazione (es. `.fileorganizer/log_<timestamp>.json`) con: percorso originale, nuovo percorso, fonte della data, hash (facoltativo: assente per i file con dimensione unica), cartelle rimosse.
- Pulsante **Annulla ultima operazione** nella GUI (come "annulla" di Windows): riporta i file ai percorsi originali, ricrea le cartelle rimosse, rimuove le cartelle di destinazione create e rimaste vuote.
- L'annullamento non sovrascrive nulla: se il file spostato non esiste più o l'originale è occupato, viene segnalato e saltato.
- Le eliminazioni dei duplicati non sono annullabili: un log con sole eliminazioni non offre "annulla"; se il log contiene anche spostamenti, questi tornano e l'esito avvisa che i file eliminati no.
- Disponibile anche da riga di comando.

## Non obiettivi (v1)
- Nessuna conversione di fuso orario.
- Nessuna modifica dei metadati dei file.
- Nessuna gestione di altri tipi di file.
