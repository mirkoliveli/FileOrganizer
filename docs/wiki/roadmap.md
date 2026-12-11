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
