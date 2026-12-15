# Roadmap e decisioni (append-only)

## 2026-12-11: versione 1
Consegnati nucleo, CLI, GUI e test. Decisioni:

- **Moduli separati dalla GUI**: nucleo senza Tkinter, testabile da terminale; GUI e CLI sono strati sottili. Motivo: sviluppo su WSL senza display, esecuzione su MX Linux.
- **`exifread` al posto di Pillow**: puro Python e leggero, legge JPEG, TIFF e RAW basati su TIFF; Pillow non legge la maggior parte dei RAW e per HEIC richiede una dipendenza aggiuntiva. I formati non leggibili ripiegano su nome file e mtime. Versioni pinnate (`exifread==3.5.1`, `pytest==9.2.0`).
- **Video via `ffprobe` con `subprocess`** (lista di argomenti, timeout 15 s). Se manca, si ripiega sulla cascata e l'anteprima mostra un avviso.
- **Formato del log**: JSON versione 1 con percorsi assoluti, scrittura atomica e periodica; schema in `architecture.md`.
- **Annullamento in corso**: controllo prima di ogni gruppo (principale + sidecar mai divisi); file già spostati restano e sono nel log; pulizia delle cartelle vuote comunque eseguita.
- **Duplicati**: azione predefinita `skip` (non muove nulla senza una scelta esplicita nell'anteprima); hash SHA-256 di tutti i file principali.
- **Anni validi 1971-2100**: scarta l'epoca zero (1970-01-01) frequente nei metadati video non impostati.
- **Undo marcato "annullato" solo senza errori di I/O**, così si può riprovare; file mancanti od originali occupati sono segnalati e saltati.
- **File spazzatura** (`Thumbs.db`, `.DS_Store`, `desktop.ini`, `._*`): non contano come contenuto nel decidere se una cartella è vuota; se eliminati sono solo registrati, non ripristinabili. I `._*` con estensione media non sono considerati file da ordinare.
- `main.py` conservato senza modifiche.

## 2026-12-13: correzioni e modalità "solo duplicati"
- **Collisioni insensibili a maiuscole/minuscole**: su exFAT `.JPG` e `.jpg` coincidono; il log reale del 2026-12-13 mostrava 84 errori "destinazione già esistente" (nessun file perso). `_reserve` ora usa `casefold()`.
- **"Interrompi" anche durante l'anteprima** (`build_plan(cancel_event=...)`, `PlanCancelled`).
- **Duplicati: azione predefinita `move`** (sposta in `duplicati/`), al posto di `skip` (che resta disponibile, invariato).
- **Modalità "solo duplicati"** (`dedupe.py`): analizza tutto l'albero, anche `YYYY_MM`/`senza_data`/`duplicati`. Originale = fuori da `duplicati/`, poi data più vecchia, poi nome più corto. Azioni: sposta in `duplicati/` o elimina definitivamente (senza cestino, non annullabile), solo in questa modalità.
- **Sicurezza delle eliminazioni**: sidecar mai eliminati; doppia conferma; ricontrollo byte per byte e della presenza dell'originale subito prima di ogni cancellazione; mai l'ultima copia; tutto nel log (`deleted`). In CLI senza `--yes` serve digitare `ELIMINA`.
- Verificato a mano su 214 duplicati reali del log: tutti identici byte per byte al loro originale.

## 2026-12-13 (2): riordino a scansione completa, elimina in riordino, icona
- **Ogni azione ricontrolla TUTTO**: `build_plan` ora scansiona anche `YYYY_MM`, `senza_data` e `duplicati` (prima li saltava e rivedeva solo le cartelle con nomi non standard). I file già al posto sono "Già a posto"; i file ordinati nella cartella sbagliata vengono corretti.
- **Originale in riordino** (`_keeper_key`): mai una copia in `duplicati/`; meglio una già ordinata (così l'archivio non viene rimescolato dai nuovi arrivi); poi il primo per percorso. In "solo duplicati" resta la regola "data più vecchia, poi nome più corto".
- **"Elimina definitivamente" anche in Riordina**, con le stesse garanzie. Le eliminazioni seguono gli spostamenti e l'originale si cerca nel nuovo percorso (`moved_to`).
- **Cartelle vuote**: in Riordina restano protette `YYYY_MM`, `senza_data`, `duplicati` (regola v1 invariata); in "solo duplicati" si rimuovono anche quelle.
- **Live Photo e duplicati**: i `.mov` sidecar partecipano al confronto come possibili originali (mai marcati duplicati). Trovato sull'archivio reale: `duplicati/IMG_7125.MOV` era identico al `.MOV` di `2014_12_02.jpg` e il riordino completo l'avrebbe spostato in `2014_12/` come file unico.
- **Icona**: SVG + PNG in `fileorganizer/assets/`, icona della finestra Tk, `packaging/install-launcher.sh` per il menu applicazioni (non eseguito automaticamente: scrive nella home).

## 2026-12-13 (3): cache degli hash e avanzamento a fasi
- **Hash solo dove serve**: un file è letto solo se la sua dimensione coincide con quella di almeno un altro candidato (file da ordinare, `.mov` Live Photo, media già in destinazione); regola unica per Riordina e Solo duplicati (`hashing.hash_shared_sizes`). Conseguenza: `PlanEntry.hash` e `moves[].hash` del log possono essere `null`; non serve all'annullamento. Duplicati e scelta dell'originale non cambiano.
- **Cache SQLite** (`sqlite3` della libreria standard) in `<cartella di lavoro>/.fileorganizer/hash_cache.sqlite3`, una per radice, chiave (percorso relativo, dimensione, `mtime_ns`), scrittura a lotti, nessun WAL (poco affidabile su exFAT/USB). Ogni errore la disattiva con un avviso e si calcola senza cache. Mai usata da `_delete_verified`: l'eliminazione resta protetta dal confronto byte per byte.
- **Interruzione a ogni blocco da 1 MiB** durante l'hash (`PlanCancelled` spostata in `models`); la cache salva i file già completati.
- **Avanzamento a fasi con nome** (`progress.ProgressEvent`, una sola callback per anteprima, esecuzione e undo; la vecchia `(fatti, totale, percorso)` è sostituita): hash a byte, barra che riparte a ogni fase, stima con media mobile mostrata dopo 5 s e l'1% dei byte. CLI su stderr solo se è un terminale.
- **Scartati/rimandati**: nessun hash in parallelo (dischi meccanici); nessuna cache delle date (da rivalutare dopo le misure); confronto parziale dei primi/ultimi KB solo se servirà.

## 2026-12-13 (3): anteprima a 7 colonne
- **Percorso e filename in colonne separate** (richiesta dell'utente): "Percorso originale", "Filename originale", "Percorso nuovo", "Filename nuovo", poi "Fonte data", "Duplicato", "Stato". Dove non c'è un nuovo percorso (duplicati saltati, file da eliminare) le due colonne "nuovo" mostrano "-". La finestra parte a 1300 px, i percorsi si allargano con la finestra, le altre colonne restano fisse; aggiunta la barra di scorrimento orizzontale. Vale per GUI e anteprima CLI (`" | "` come separatore).
- **Percorsi relativi nell'anteprima** (richiesta dell'utente): gli originali sono relativi alla cartella di origine, i nuovi alla destinazione (`.` = la radice); anche l'originale citato nella colonna "Duplicato" è relativo; un percorso fuori da origine e destinazione resta assoluto. La CLI stampa prima `Origine:` e `Destinazione:`. Funzione `viewmodel.relative_path`.
## 2026-12-15: controllo delle date e anteprima grafica dei duplicati
- **Controllo delle date**: mai date nel futuro (ora + 1 giorno, orologio iniettabile) al posto del tetto 2100; intervallo di anni plausibili facoltativo (`--min-year`/`--max-year`, campi "Anni plausibili: da/a"): una data fuori intervallo è scartata e la cascata prosegue (EXIF, video, nome file, mtime, `senza_data`); le fonti scartate sono registrate in `PlanEntry.discarded_sources` e mostrate in "Fonte data". Le funzioni delle singole fonti non applicano più il tetto: lo fa solo `DateResolver`. Le date prima del 1971 senza `min_year` restano scartate in silenzio.
- **Date sospette**: tag `sospetta` e casella "Solo date sospette". Con intervallo = una fonte scartata; senza intervallo = anno fuori da [P2 - 2, P98 + 2] sui soli principali datati, con almeno 50 principali datati (sotto, nessuna segnalazione); i sidecar ereditano. In "Solo duplicati" i percentili usano solo le copie nel piano. CLI: `(sospetta)` e `Sospette: N` solo se N > 0. Con 2 anomalie su 60 file la seconda fissa il limite e non è segnalata (limite noto del percentile).
- **Anteprima grafica dei duplicati**: finestra affiancata (originale/copia) con miniature da `thumbnails.py`, senza Tk. Scelta Pillow contro ffmpeg per prestazioni: Pillow per le immagini (`draft` JPEG decodifica già ridotto, nessun processo esterno), ffmpeg solo per i video (un fotogramma a 1 s). Fallimento o ffmpeg assente = segnaposto, mai eccezioni. Thread worker, coda messaggi esistente, cache LRU. `Pillow==13.0.0` aggiunto a `requirements.txt`. Durata dei video non mostrata (richiederebbe un'altra chiamata a ffprobe).
- Test: 233 (28 in `test_date_control.py`, 9 in `test_thumbnails.py`). GUI non provata su display in questo passaggio.
- 2026-12-15 (verifica): prova GUI su display reale; la barra superiore usciva dalla finestra a 1300 px, quindi "Solo date sospette" e "Annulla ultima operazione" sono passati su una seconda riga e la colonna "Fonte data" è stata allargata. Aggiunto un test su `is_valid_date` (mutazione sopravvissuta). Test: 234.
