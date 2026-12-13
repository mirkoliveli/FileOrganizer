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
