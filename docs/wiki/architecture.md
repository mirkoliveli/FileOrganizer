# Architettura

Il nucleo non importa Tkinter; GUI e CLI dipendono dal nucleo, mai il contrario.

## Moduli (`fileorganizer/`)

| Modulo | Compito |
|---|---|
| `formats` | Estensioni foto/video/sidecar, funzioni `is_*` case-insensitive. |
| `models` | `DateSource`, `DupAction`, `EntryStatus`, `PlanEntry`, `Plan`, `ExecResult`, `UndoResult`. |
| `scanner` | Scansione ricorsiva; salta `.fileorganizer` e, sotto la destinazione, `YYYY_MM`, `senza_data`, `duplicati` (così una seconda esecuzione non riprocessa nulla), salvo `include_managed=True` (usato da riordino e solo duplicati: ogni operazione ricontrolla tutto); `is_organized_path` riconosce i file già in `YYYY_MM/` o `senza_data/`; ignora file spazzatura (`._*`). |
| `fsutil` | File spazzatura e rimozione cartelle vuote (condivise da executor e undo). |
| `dates` | Cascata della data; `DateResolver` con passi iniettabili, `FfprobeReader` con runner iniettabile. |
| `hashing` | SHA-256 a blocchi e `HashCache`. |
| `planner` | `build_plan`, `finalize` (anche modalità "solo duplicati"), `set_global_action`, `set_entry_action`, `resolve_dest`, `PlanCancelled`. |
| `dedupe` | `build_dedupe_plan`: modalità "solo duplicati" (tutto l'albero, scelta dell'originale). |
| `executor` | `execute(plan, dry_run, progress_cb, cancel_event)`; `_delete_verified` per le eliminazioni. |
| `journal` | Scrittura atomica/lettura log, `last_log`. |
| `undo` | `undo(log_path)`. |
| `viewmodel` | Righe dell'anteprima e riepilogo (testabili senza Tkinter). |
| `cli`, `gui`, `__main__` | Interfacce; `__main__` apre la GUI senza argomenti, la CLI con argomenti. |

## Flusso
1. `scan(include_managed=True)` -> file media e sidecar di TUTTO l'albero, comprese le cartelle gestite.
2. Raggruppamento: principale = prima foto per nome base (altrimenti primo video); `.xmp`/`.aae` e, se c'è una foto, il `.mov` omonimo (Live Photo) sono sidecar e seguono il principale. Sidecar orfani non vengono toccati.
3. Data: cascata EXIF (`DateTimeOriginal`, poi `DateTimeDigitized`) per le foto, `creation_time` ffprobe per i video, poi data nel nome, poi mtime, poi nessuna (`senza_data`). Anni validi 1971-2100.
4. Hash di tutti i file principali; confronto con i file già in destinazione fuori dall'origine (hashati solo se la dimensione coincide). Originale di ogni gruppo (`_keeper_key`): mai una copia in `duplicati/`, meglio una già ordinata (`YYYY_MM`, `senza_data`), poi il primo per percorso; gli altri sono duplicati.
5. `finalize`: assegna i target in ordine deterministico (data, percorso). Per ogni gruppo prova le basi `AAAA_MM_GG`, `AAAA_MM_GG_HHMMSS`, `..._2`, `_3`; la base vale per tutto il gruppo e tutti i percorsi devono essere liberi (su disco e nel piano). Senza data e duplicati spostati usano il nome originale con suffisso `_1`, `_2`. Azione duplicati: `move` (`duplicati/`, predefinita; le copie già lì restano `IN_PLACE`), `skip` (resta dov'è), `keep` (file normale), `delete` (principale `DELETE`, sidecar `KEPT`), con override per singolo file. I file già al posto giusto sono `IN_PLACE`. I nomi riservati si confrontano con `casefold()`: su exFAT/FAT/NTFS `a.JPG` e `a.jpg` sono lo stesso file.
6. `execute`: crea le cartelle al bisogno, sposta gruppo per gruppo (mai sovrascrivere: se un target esiste il gruppo è saltato e registrato come errore), poi rimuove le cartelle vuote sotto l'origine (anche con soli file spazzatura), mai radici né cartelle gestite.
7. `undo`: ricrea le cartelle rimosse, riporta i file in ordine inverso, rimuove le cartelle create rimaste vuote.

### Modalità "solo duplicati"
`build_dedupe_plan` (`Plan.mode = "duplicates"`): scansione di tutto l'albero (`include_managed=True`), raggruppamento principale + sidecar, hash solo dei file con dimensione condivisa (file vuoti, link simbolici e hard link esclusi; i `.mov` delle Live Photo partecipano come possibili originali ma non sono mai toccati da soli), gruppi per hash. Originale: fuori da `duplicati/`, poi data più vecchia (stessa cascata di date), poi nome più corto, poi percorso. Le voci del piano sono solo le copie (principale + sidecar); `duplicate_of` indica l'originale, che non si tocca mai. `finalize` in questa modalità: `delete` -> principale `DELETE`, sidecar `KEPT`; `move` -> `duplicati/` col nome attuale (`IN_PLACE` se già lì).

`execute`: prima gli spostamenti, poi le eliminazioni (valide anche in riordino: l'originale si cerca nel nuovo percorso tramite `moved_to`, ricavato dai `moves` del log). `_delete_verified` ricontrolla subito prima di cancellare: originale esistente e non tra i file da eliminare, non lo stesso file (hard link), stessa dimensione e contenuto identico byte per byte (`filecmp`); dopo la cancellazione verifica che l'originale esista ancora (altrimenti ferma l'esecuzione). Cartelle vuote rimosse, comprese quelle gestite (restano radice e `.fileorganizer`).

Dry-run: `build_plan` è di sola lettura e `execute(dry_run=True)` non scrive nulla (né log né cartelle).

## Formato del log

`<destinazione>/.fileorganizer/log_<YYYYMMDD_HHMMSS>.json` (suffisso `_2`... se esiste). Percorsi assoluti, date ISO.

```json
{
  "version": 1,
  "run_id": "20230415_102030",
  "started_at": "2023-04-15T10:20:30",
  "finished_at": "2023-04-15T10:21:02",
  "status": "completed",
  "source_root": "/home/u/Foto",
  "dest_root": "/home/u/Foto",
  "options": {"duplicates": "move", "mode": "organize"},
  "moves": [{"original": "...", "new": "...", "date_source": "exif",
             "hash": "<sha256>", "role": "main", "duplicate": false}],
  "deleted": [{"path": "...", "original": "...", "hash": "<sha256>", "size": 1234,
               "date_source": "mtime", "verified": "byte_a_byte"}],
  "created_dirs": [], "removed_dirs": [], "removed_junk": [],
  "skipped": [{"path": "...", "reason": "duplicate", "duplicate_of": "..."}],
  "errors": [{"path": "...", "message": "..."}],
  "undone": false
}
```

- `status`: `running`, `completed`, `cancelled`, `undone`. `date_source`: `exif`, `video_meta`, `filename`, `mtime`, `none`. `role`: `main` o `sidecar`.
- `moves` in ordine di esecuzione; `created_dirs` in ordine di creazione; `removed_dirs` dalla più profonda.
- Il log è scritto all'inizio (`running`), riscritto ogni 50 spostamenti e alla fine, con file temporaneo e `os.replace`.
- Un log viene scritto solo se c'è almeno uno spostamento, un'eliminazione o una cartella creata/rimossa. `skipped[].reason`: `duplicate`, `in_place`, `sidecar_kept`.
- `deleted` (solo "solo duplicati"): non ripristinabile. Un log con sole eliminazioni non è annullabile (`is_undoable`); se ha anche spostamenti, `undo` li ripristina e riporta `deleted_not_restored`.
- Dopo l'annullamento: `undone: true`, `status: undone` e `undo_report` (solo se non ci sono errori di I/O; altrimenti si può riprovare). `last_log` salta i log annullati o senza nulla da annullare.

## Annullamento in corso (Annulla)
- `cancel_event` (`threading.Event`) è controllato prima di ogni gruppo; un gruppo (principale + sidecar) non si divide mai. Lo spostamento già avviato non viene interrotto.
- I file già spostati restano al nuovo posto e sono nel log (`status: cancelled`); la pulizia delle cartelle vuote viene comunque eseguita e registrata. "Annulla ultima operazione" riporta tutto allo stato iniziale.

## GUI
- Import di Tkinter protetto (`TK_AVAILABLE`); senza `python3-tk` o senza display `main()` stampa un messaggio e restituisce 1.
- Scansione, esecuzione e annullamento girano in thread; comunicano con la GUI solo tramite `queue.Queue` svuotata con `after()`. I thread non toccano i widget.
- Icona della finestra: `iconphoto` con i PNG di `fileorganizer/assets/` (se mancano o Tk non li legge, nessun errore).
- Menu "Operazione" (Riordina / Solo duplicati): cambiarlo scarta il piano e aggiorna le azioni offerte (in Riordina: sposta, salta, tieni entrambi, elimina); in "Solo duplicati" la destinazione è disabilitata (si lavora nella cartella di origine). L'eliminazione chiede due conferme.
- "Esegui" abilitato solo con un piano valido; "Interrompi" durante anteprima ed esecuzione; "Annulla ultima operazione" quando `last_log` trova un log.
