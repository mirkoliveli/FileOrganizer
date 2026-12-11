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
- Duplicato = stesso contenuto (hash, es. SHA-256), indipendentemente dal nome.
- Gestiti nell'anteprima: colonna "duplicato", azione globale (salta / sposta in `duplicati/` / tieni entrambi) modificabile per singolo file.
- Il confronto avviene anche con i file già presenti nella destinazione.

## Flusso (GUI)
1. Selezione cartella origine (obbligatoria) e destinazione (opzionale).
2. Scansione ricorsiva e calcolo del piano.
3. **Anteprima obbligatoria**: tabella da -> a, fonte della data, duplicati, senza data. Nessuno spostamento senza conferma.
4. Esecuzione con barra di avanzamento e pulsante **Annulla** (interrompe in corso: i file già spostati restano al nuovo posto e sono registrati nel log).
5. Rimozione delle cartelle rimaste vuote (ignorando `Thumbs.db`, `.DS_Store` e simili). Mai rimuovere la radice di origine né le cartelle `YYYY_MM` / `senza_data` / `duplicati`.
6. Riepilogo finale: spostati, saltati, duplicati, senza data, errori.

## Log e annullamento
- Ogni esecuzione scrive un log JSON nella destinazione (es. `.fileorganizer/log_<timestamp>.json`) con: percorso originale, nuovo percorso, fonte della data, hash, cartelle rimosse.
- Pulsante **Annulla ultima operazione** nella GUI (come "annulla" di Windows): riporta i file ai percorsi originali, ricrea le cartelle rimosse, rimuove le cartelle di destinazione create e rimaste vuote.
- L'annullamento non sovrascrive nulla: se il file spostato non esiste più o l'originale è occupato, viene segnalato e saltato.
- Disponibile anche da riga di comando.

## Non obiettivi (v1)
- Nessuna conversione di fuso orario.
- Nessuna modifica dei metadati dei file.
- Nessuna gestione di altri tipi di file.
