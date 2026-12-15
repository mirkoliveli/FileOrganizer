<p align="center"><img src="fileorganizer/assets/icon_128.png" alt="Icona di FileOrganizer" width="96"></p>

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
- `ffmpeg`: fornisce `ffprobe`, usato per la data dei video, e serve anche per la miniatura dei video nell'anteprima grafica. Senza, per i video si usano nome file e data di modifica (l'anteprima mostra un avviso) e la miniatura è un segnaposto.
- `Pillow` (in `requirements.txt`, versione fissata): miniature delle immagini nell'anteprima grafica dei duplicati.

### Controllo delle date
- Le date nel futuro (oltre domani) sono sempre scartate, per tutte le fonti.
- Facoltativo: **Anni plausibili da/a** nella GUI, oppure `--min-year` / `--max-year` in `organize` e `duplicates`. Una data fuori intervallo viene scartata e si passa alla fonte successiva (EXIF, video, nome file, data di modifica); la colonna "Fonte data" indica cosa è stato scartato (es. "nome fuori intervallo"). Se nessuna fonte è valida il file va in `senza_data/`.
- Le righe con data **sospetta** hanno il tag arancione (CLI: `(sospetta)`; il riepilogo mostra `Sospette: N` se N > 0) e la casella **Solo date sospette** filtra la tabella. Sospetta = con intervallo, una fonte scartata; senza intervallo, anno fuori da [2º percentile - 2, 98º percentile + 2] (solo se ci sono almeno 50 file datati). I sidecar ereditano il valore del principale.

### Anteprima grafica dei duplicati
Doppio clic su un duplicato (o "Anteprima grafica…" nel menu contestuale): finestra con originale a sinistra e copia a destra (miniatura, percorso, nome, dimensione, data, risoluzione), azione prevista, pulsanti per cambiarla, "Precedente" / "Successivo" (anche frecce sinistra/destra; Esc chiude). Le miniature si caricano in un thread separato.

## Uso

Interfaccia grafica:

```bash
.venv/bin/python -m fileorganizer
```

1. Scegliere l'**Operazione**: *Riordina* (cartelle ANNO_MESE) oppure *Solo duplicati* (vedi sotto).
2. Scegliere la cartella di origine (obbligatoria) e, in *Riordina*, la destinazione (vuota = stessa cartella di origine).
3. **Anteprima**: tabella con percorso e filename dell'originale, percorso e filename nuovi (colonne separate, percorsi relativi: gli originali alla cartella di origine, i nuovi alla destinazione, `.` = la cartella stessa), fonte della data, duplicati, stato, file senza data. È un passo obbligatorio: "Esegui" resta disabilitato finché non c'è un'anteprima.
4. Scegliere cosa fare dei duplicati (*Riordina*: sposta in `duplicati/` (predefinito) / salta / tieni entrambi / elimina definitivamente; *Solo duplicati*: sposta in `duplicati/` / elimina definitivamente); con il tasto destro su una riga si cambia per il singolo file.
5. **Esegui** (con conferma). **Interrompi** ferma l'anteprima o l'operazione in corso: i file già spostati restano al nuovo posto e sono nel log.
6. **Annulla ultima operazione** riporta i file ai percorsi originali.

Ogni operazione **ricontrolla tutta la cartella di origine**, comprese `YYYY_MM`, `senza_data` e `duplicati`, non solo i file con nomi non standard: i file già al posto risultano "Già a posto", quelli nella cartella sbagliata o senza più il nome giusto vengono spostati o rinominati.

### Solo duplicati

Cerca e gestisce esclusivamente i duplicati (stesso contenuto, SHA-256) in tutta la cartella scelta, comprese `YYYY_MM`, `senza_data` e `duplicati`. Non rinomina né riordina.

- Originale: la copia fuori da `duplicati/` con la data più vecchia, a parità di data quella con il nome più corto.
- *Sposta in duplicati*: nome attuale (con `_1`, `_2` se occupato); annullabile.
- *Elimina definitivamente* (disponibile anche in *Riordina*): **senza cestino e non annullabile**. L'anteprima mostra file e spazio recuperato, c'è una doppia conferma, e prima di ogni cancellazione si ricontrolla byte per byte che l'originale esista e sia identico (altrimenti il file resta e l'errore è nel log). I sidecar (`.xmp`, `.aae`, `.mov` abbinati) non vengono mai eliminati.
- Le cartelle rimaste vuote vengono rimosse; tutto è nel log.

Riga di comando:

```bash
.venv/bin/python -m fileorganizer duplicates ~/Foto --dry-run               # solo duplicati: anteprima
.venv/bin/python -m fileorganizer duplicates ~/Foto --action move           # sposta in duplicati/
.venv/bin/python -m fileorganizer duplicates ~/Foto --action delete         # chiede di digitare ELIMINA
.venv/bin/python -m fileorganizer organize ~/Foto --dry-run               # solo anteprima
.venv/bin/python -m fileorganizer organize ~/Foto --dest ~/Ordinate --duplicates move
.venv/bin/python -m fileorganizer organize ~/Foto --yes                   # senza conferma
.venv/bin/python -m fileorganizer organize ~/Foto --duplicates delete     # elimina i duplicati (chiede ELIMINA)
.venv/bin/python -m fileorganizer undo --dest ~/Ordinate                  # annulla l'ultima operazione
.venv/bin/python -m fileorganizer undo --log ~/Ordinate/.fileorganizer/log_20240102_030405.json
```

Codici di uscita: 0 ok, 1 errori durante l'operazione, 2 uso errato.

## Regole

- Data: EXIF (`DateTimeOriginal`, poi `CreateDate`) -> metadati video -> data nel nome file -> data di modifica -> cartella `senza_data/` (le fonti con data futura o fuori dall'intervallo scelto sono saltate). L'ora è quella scritta nel file, senza conversione di fuso.
- Nome in conflitto: `AAAA_MM_DD.ext`, poi `AAAA_MM_DD_HHMMSS.ext`, poi `..._2`, `_3`. Nessun file viene mai sovrascritto.
- Sidecar (`.xmp`, `.aae` e il `.MOV` di una Live Photo) seguono il file principale con lo stesso nome base.
- Duplicati: stesso contenuto (SHA-256), anche rispetto ai file già nella destinazione. Azione predefinita: sposta in `duplicati/`.
- Cartelle rimaste vuote (anche con soli `Thumbs.db`, `.DS_Store`, `desktop.ini`, `._*`) vengono rimosse; in *Riordina* mai la cartella di origine né `YYYY_MM`, `senza_data`, `duplicati`; in *Solo duplicati* sono rimosse anche quelle gestite, mai la radice.
- Originale tra copie identiche in *Riordina*: mai una copia in `duplicati/`; meglio una già ordinata (`YYYY_MM`, `senza_data`); a parità, il primo per percorso. Le copie già in `duplicati/` restano lì ("Già a posto"); un file unico finito in `duplicati/` non è un duplicato e viene ordinato.
- Formati: JPG/JPEG, PNG, HEIC, GIF, WEBP, TIFF, RAW (CR2, NEF, ARW, DNG, GPR); MP4, MOV, AVI, MKV, 3GP, LRV. Gli altri file non vengono toccati.

## Log e annullamento

Il log è in `<destinazione>/.fileorganizer/log_<data_ora>.json` (percorso originale e nuovo, fonte della data, hash (vuoto per i file con dimensione unica: l'hash si calcola solo dove serve a trovare i duplicati), file eliminati con il loro originale, cartelle create e rimosse). L'annullamento non sovrascrive nulla: se il file spostato non esiste più o l'originale è occupato, lo segnala e lo salta.

Cache degli hash: i giri successivi sullo stesso archivio sono molto più veloci grazie a `<cartella>/.fileorganizer/hash_cache.sqlite3` (percorsi relativi, vale finché dimensione e data di modifica non cambiano). Si può cancellare in sicurezza; se è illeggibile viene ignorata. Non è mai usata per la verifica prima di eliminare un duplicato.
Avanzamento: l'anteprima mostra le fasi con nome (Scansione, Date, Hash, Confronto) con la barra che riparte a ogni fase; da riga di comando le stesse fasi vanno su stderr solo se è un terminale.
Limiti: i duplicati eliminati non sono ripristinabili. I file spazzatura (`Thumbs.db`, ecc.) eliminati con le cartelle vuote sono solo registrati, non ripristinabili. Date fuori dall'intervallo 1971-2100 (es. epoca zero) sono ignorate.

## Icona e menu delle applicazioni

L'icona è in `fileorganizer/assets/` (`icon.svg` e PNG da 256 a 32 px) e compare nella finestra. Per averla anche nel menu delle applicazioni di MX Linux:

```bash
packaging/install-launcher.sh            # scrive solo in ~/.local/share (nessun sudo)
packaging/install-launcher.sh --remove   # lo toglie
```

I PNG si rigenerano dall'SVG con `rsvg-convert -w 256 -h 256 icon.svg -o icon_256.png` (e così via per le altre misure).

## Test

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

I test girano senza display e senza `ffprobe` (simulato).
