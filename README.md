# FileOrganizer

Ordina foto e video in cartelle navigabili in base a quando sono stati scattati:

```
<destinazione>/ANNO_MESE/AAAA_MM_DD.ext      es. 2023_04/2023_04_15.jpg
```

Ogni esecuzione scrive un log e può essere annullata (GUI o riga di comando).
Specifiche complete in [SPEC.md](SPEC.md). Il vecchio `main.py` (spostamento per estensione) è
conservato così com'è e non fa parte del nuovo programma.

## Installazione (MX Linux / Debian)

```bash
sudo apt install python3-tk python3-venv ffmpeg
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

- `python3-tk`: interfaccia grafica.
- `ffmpeg`: fornisce `ffprobe`, usato per la data dei video. Senza, per i video si usano nome file e data di modifica (l'anteprima mostra un avviso).

## Uso

Interfaccia grafica:

```bash
.venv/bin/python -m fileorganizer
```

1. Scegliere la cartella di origine (obbligatoria) e, se serve, la destinazione (vuota = stessa cartella di origine).
2. **Anteprima**: tabella da -> a, fonte della data, duplicati, file senza data. È un passo obbligatorio: "Esegui" resta disabilitato finché non c'è un'anteprima.
3. Scegliere cosa fare dei duplicati (salta / sposta in `duplicati/` / tieni entrambi); con il tasto destro su una riga si cambia per il singolo file.
4. **Esegui** (con conferma). **Annulla** ferma l'operazione in corso: i file già spostati restano al nuovo posto e sono nel log.
5. **Annulla ultima operazione** riporta i file ai percorsi originali.

Riga di comando:

```bash
.venv/bin/python -m fileorganizer organize ~/Foto --dry-run               # solo anteprima
.venv/bin/python -m fileorganizer organize ~/Foto --dest ~/Ordinate --duplicates move
.venv/bin/python -m fileorganizer organize ~/Foto --yes                   # senza conferma
.venv/bin/python -m fileorganizer undo --dest ~/Ordinate                  # annulla l'ultima operazione
.venv/bin/python -m fileorganizer undo --log ~/Ordinate/.fileorganizer/log_20240102_030405.json
```

Codici di uscita: 0 ok, 1 errori durante l'operazione, 2 uso errato.

## Regole

- Data: EXIF (`DateTimeOriginal`, poi `CreateDate`) -> metadati video -> data nel nome file -> data di modifica -> cartella `senza_data/`. L'ora è quella scritta nel file, senza conversione di fuso.
- Nome in conflitto: `AAAA_MM_DD.ext`, poi `AAAA_MM_DD_HHMMSS.ext`, poi `..._2`, `_3`. Nessun file viene mai sovrascritto.
- Sidecar (`.xmp`, `.aae` e il `.MOV` di una Live Photo) seguono il file principale con lo stesso nome base.
- Duplicati: stesso contenuto (SHA-256), anche rispetto ai file già nella destinazione. Azione predefinita: salta.
- Cartelle rimaste vuote (anche con soli `Thumbs.db`, `.DS_Store`, `desktop.ini`, `._*`) vengono rimosse; mai la cartella di origine né `YYYY_MM`, `senza_data`, `duplicati`.
- Formati: JPG/JPEG, PNG, HEIC, GIF, WEBP, TIFF, RAW (CR2, NEF, ARW, DNG, GPR); MP4, MOV, AVI, MKV, 3GP, LRV. Gli altri file non vengono toccati.

## Log e annullamento

Il log è in `<destinazione>/.fileorganizer/log_<data_ora>.json` (percorso originale e nuovo, fonte della data, hash, cartelle create e rimosse). L'annullamento non sovrascrive nulla: se il file spostato non esiste più o l'originale è occupato, lo segnala e lo salta.

Limiti: i file spazzatura (`Thumbs.db`, ecc.) eliminati con le cartelle vuote sono solo registrati, non ripristinabili. Date fuori dall'intervallo 1971-2100 (es. epoca zero) sono ignorate.

## Test

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

I test girano senza display e senza `ffprobe` (simulato).
