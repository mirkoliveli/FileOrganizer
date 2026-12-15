# Architettura

Il nucleo non importa Tkinter; GUI e CLI dipendono dal nucleo, mai il contrario.

## Moduli (`fileorganizer/`)

| Modulo | Compito |
|---|---|
| `formats` | Estensioni foto/video/sidecar, funzioni `is_*` case-insensitive. |
| `models` | `DateSource`, `DupAction`, `EntryStatus`, `PlanEntry`, `Plan`, `ExecResult`, `UndoResult`. |
| `scanner` | Scansione ricorsiva; salta `.fileorganizer` e, sotto la destinazione, `YYYY_MM`, `senza_data`, `duplicati` (così una seconda esecuzione non riprocessa nulla), salvo `include_managed=True` (usato da riordino e solo duplicati: ogni operazione ricontrolla tutto); `is_organized_path` riconosce i file già in `YYYY_MM/` o `senza_data/`; ignora file spazzatura (`._*`). |
| `fsutil` | File spazzatura e rimozione cartelle vuote (condivise da executor e undo). |
| `dates` | Cascata della data; `DateResolver` (passi, `min_year`/`max_year` e `clock` iniettabili; `resolve_detailed` restituisce `Resolution(date, source, discarded)`), `parse_year_interval`, `is_valid_date` (tetto = ora + 1 giorno), `FfprobeReader` con runner iniettabile. Il tetto è applicato solo dal resolver, così registra cosa scarta. |
| `thumbnails` | Miniature senza Tk: Pillow per le immagini (`draft` per JPEG, `exif_transpose`), `ffmpeg` solo per i video (un fotogramma a 1 s, PNG su pipe, timeout, runner iniettabile); segnaposto se fallisce; `ThumbnailCache` LRU con lock. Restituisce byte PNG per `tk.PhotoImage`. |
| `progress` | `ProgressEvent` (fase con nome, `i/N`, file, byte, tempo) e `PhaseTracker`; nessuna dipendenza da Tkinter. |
| `hashing` | `sha256_file` (blocchi da 1 MiB, interruzione e byte letti), `HashCache` (memoria + cache su disco), `hash_shared_sizes` (hash solo dove serve), `default_hasher`. |
| `hashstore` | `HashStore`: cache degli hash in SQLite (`.fileorganizer/hash_cache.sqlite3`). |
| `planner` | `build_plan`, `finalize` (anche modalità "solo duplicati"), `set_global_action`, `set_entry_action`, `resolve_dest`; `PlanCancelled` è in `models` e resta importabile da qui. |
| `dedupe` | `build_dedupe_plan`: modalità "solo duplicati" (tutto l'albero, scelta dell'originale). |
| `executor` | `execute(plan, dry_run, progress_cb, cancel_event)` (fasi "Spostamento" e "Verifica ed eliminazione"); `_delete_verified` per le eliminazioni. |
| `journal` | Scrittura atomica/lettura log, `last_log`. |
| `undo` | `undo(log_path)`. |
| `viewmodel` | Righe dell'anteprima, riepilogo e testo di avanzamento (`status_text`, `RateEstimator`, formati di dimensioni/velocità/tempo); testabili senza Tkinter. |
| `cli`, `gui`, `__main__` | Interfacce; `__main__` apre la GUI senza argomenti, la CLI con argomenti. |

## Flusso
1. `scan(include_managed=True)` -> file media e sidecar di TUTTO l'albero, comprese le cartelle gestite.
2. Raggruppamento: principale = prima foto per nome base (altrimenti primo video); `.xmp`/`.aae` e, se c'è una foto, il `.mov` omonimo (Live Photo) sono sidecar e seguono il principale. Sidecar orfani non vengono toccati.
3. Data: cascata EXIF (`DateTimeOriginal`, poi `DateTimeDigitized`) per le foto, `creation_time` ffprobe per i video, poi data nel nome, poi mtime, poi nessuna (`senza_data`). Valide: dal 1971 a ora + 1 giorno, ed entro l'intervallo utente se dato; una data scartata fa proseguire la cascata e finisce in `PlanEntry.discarded_sources`. `planner.mark_suspicious(plan, has_interval)` imposta `PlanEntry.suspicious` (con intervallo: fonte scartata; senza: anno fuori da [P2-2, P98+2] sui soli principali datati, con `SUSPICIOUS_MIN_DATED=50`; i sidecar ereditano; in "Solo duplicati" i percentili usano solo le copie nel piano). `Plan.summary()` ha la chiave `sospette`.
4. Hash "solo dove serve" (`hashing.hash_shared_sizes`, stessa regola di Riordina e Solo duplicati): candidati = file principali, `.mov` delle Live Photo e media già in destinazione fuori dall'origine; un candidato è letto solo se la sua dimensione coincide con quella di almeno un altro candidato (o se la cache ha un hash valido). `PlanEntry.hash` resta `None` per gli altri. Fasi dell'anteprima di Riordina: 1/4 Scansione, 2/4 Date, 3/4 Hash, 4/4 Confronto. Originale di ogni gruppo (`_keeper_key`): mai una copia in `duplicati/`, meglio una già ordinata (`YYYY_MM`, `senza_data`), poi il primo per percorso; gli altri sono duplicati.
5. `finalize`: assegna i target in ordine deterministico (data, percorso). Per ogni gruppo prova le basi `AAAA_MM_GG`, `AAAA_MM_GG_HHMMSS`, `..._2`, `_3`; la base vale per tutto il gruppo e tutti i percorsi devono essere liberi (su disco e nel piano). Senza data e duplicati spostati usano il nome originale con suffisso `_1`, `_2`. Azione duplicati: `move` (`duplicati/`, predefinita; le copie già lì restano `IN_PLACE`), `skip` (resta dov'è), `keep` (file normale), `delete` (principale `DELETE`, sidecar `KEPT`), con override per singolo file. I file già al posto giusto sono `IN_PLACE`. I nomi riservati si confrontano con `casefold()`: su exFAT/FAT/NTFS `a.JPG` e `a.jpg` sono lo stesso file.
6. `execute`: crea le cartelle al bisogno, sposta gruppo per gruppo (mai sovrascrivere: se un target esiste il gruppo è saltato e registrato come errore), poi rimuove le cartelle vuote sotto l'origine (anche con soli file spazzatura), mai radici né cartelle gestite.
7. `undo`: ricrea le cartelle rimosse, riporta i file in ordine inverso, rimuove le cartelle create rimaste vuote.

### Modalità "solo duplicati"
`build_dedupe_plan` (`Plan.mode = "duplicates"`): scansione di tutto l'albero (`include_managed=True`), raggruppamento principale + sidecar, hash solo dei file con dimensione condivisa, con lo stesso `hash_shared_sizes` di Riordina (file vuoti, link simbolici e hard link esclusi; i `.mov` delle Live Photo partecipano come possibili originali ma non sono mai toccati da soli), gruppi per hash. Fasi: 1/3 Scansione, 2/3 Hash, 3/3 Confronto (data dei gruppi di duplicati, scelta dell'originale, `finalize`). Originale: fuori da `duplicati/`, poi data più vecchia (stessa cascata di date), poi nome più corto, poi percorso. Le voci del piano sono solo le copie (principale + sidecar); `duplicate_of` indica l'originale, che non si tocca mai. `finalize` in questa modalità: `delete` -> principale `DELETE`, sidecar `KEPT`; `move` -> `duplicati/` col nome attuale (`IN_PLACE` se già lì).

`execute`: prima gli spostamenti, poi le eliminazioni (valide anche in riordino: l'originale si cerca nel nuovo percorso tramite `moved_to`, ricavato dai `moves` del log). `_delete_verified` ricontrolla subito prima di cancellare: originale esistente e non tra i file da eliminare, non lo stesso file (hard link), stessa dimensione e contenuto identico byte per byte (`filecmp`); dopo la cancellazione verifica che l'originale esista ancora (altrimenti ferma l'esecuzione). Cartelle vuote rimosse, comprese quelle gestite (restano radice e `.fileorganizer`).

Dry-run: `build_plan` è di sola lettura, salvo la cache degli hash (`.fileorganizer/hash_cache.sqlite3`); `execute(dry_run=True)` non scrive nulla (né log né cartelle).
## Cache degli hash
- File `<cartella di lavoro>/.fileorganizer/hash_cache.sqlite3`; ogni file va nella cache della radice che lo contiene (la più profonda tra origine e destinazione). Tabella `hashes(path, size, mtime_ns, sha256)`, `user_version = 1`. Chiave: percorso RELATIVO alla radice (funziona anche se il disco cambia punto di mount); vale solo se coincidono dimensione e `mtime_ns`, altrimenti si ricalcola e la riga è sostituita.
- `HashCache(store=HashStore(roots))` mantiene l'interfaccia `hasher(path)`; `peek(path)` dice se l'hash è noto senza leggere il file. Connessione aperta alla prima richiesta nel thread che la usa (la GUI lavora in un thread); giornale di default (non WAL, poco affidabile su exFAT/USB). Scrittura a lotti (500 voci) e `flush` finale anche se l'anteprima è interrotta o fallisce.
- Robustezza: database corrotto, bloccato, versione sconosciuta o cartella in sola lettura disattivano la cache di quella radice con un avviso in `plan.notes`; si calcola senza cache, senza eccezioni e senza riparare il file. La cartella `.fileorganizer` viene creata solo quando c'è qualcosa da scrivere.
- **Mai usata per la verifica prima dell'eliminazione**: `executor._delete_verified` non importa `hashing` e confronta i byte con `filecmp` (test con riga di cache falsificata).
- Il file non è un media, non corrisponde a `log_*.json` e `.fileorganizer` è saltata dallo scanner e protetta dalla pulizia delle cartelle vuote. Si può cancellare in sicurezza: al giro successivo si ricalcola.
## Avanzamento
- Una sola callback `cb(ProgressEvent)` per `build_plan`, `build_dedupe_plan`, `execute` e `undo` (`progress.PhaseTracker` costruisce gli eventi). Campi: `phase`, `phase_index`, `phase_count`, `done`, `total` (0 = durata indeterminata), `bytes_done`, `bytes_total` (solo fase Hash), `path`, `elapsed`.
- Fasi: Riordina 1/4 Scansione, 2/4 Date, 3/4 Hash, 4/4 Confronto; Solo duplicati 1/3 Scansione, 2/3 Hash, 3/3 Confronto; esecuzione "Spostamento" e/o "Verifica ed eliminazione" (solo fasi con lavoro, `done` riparte da 0); annullamento "Ripristino" 1/1. La fase Hash compare sempre nell'anteprima (anche 0/0) per mantenere vera la numerazione.
- La fase Hash avanza a byte (i video pesano più delle foto); gli hash già in cache non contano nei byte totali. Gli eventi a ogni blocco sono limitati a uno ogni 0,1 s.
- GUI: la barra riparte a ogni fase (scorrimento indeterminato se `total == 0`); testo sotto la barra da `viewmodel.status_text` (es. `Hash 3/4: 1.240 / 2.100 file · 3,2 / 8,8 GB · 41 MB/s · ~2 min`; velocità e tempo residuo compaiono dopo 5 s e l'1% dei byte, con media mobile esponenziale). CLI: stesse fasi su stderr solo se è un terminale (riga aggiornata al massimo ogni 0,5 s); stdout e codici di uscita non cambiano.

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
             "hash": "<sha256>|null", "role": "main", "duplicate": false}],
  "deleted": [{"path": "...", "original": "...", "hash": "<sha256>", "size": 1234,
               "date_source": "mtime", "verified": "byte_a_byte"}],
  "created_dirs": [], "removed_dirs": [], "removed_junk": [],
  "skipped": [{"path": "...", "reason": "duplicate", "duplicate_of": "..."}],
  "errors": [{"path": "...", "message": "..."}],
  "undone": false
}
```

- `moves[].hash` può essere `null`: l'hash è calcolato solo per i file che condividono la dimensione con altri (serve a trovare i duplicati, non all'annullamento). `deleted[].hash` è sempre valorizzato.
- `status`: `running`, `completed`, `cancelled`, `undone`. `date_source`: `exif`, `video_meta`, `filename`, `mtime`, `none`. `role`: `main` o `sidecar`.
- `moves` in ordine di esecuzione; `created_dirs` in ordine di creazione; `removed_dirs` dalla più profonda.
- Il log è scritto all'inizio (`running`), riscritto ogni 50 spostamenti e alla fine, con file temporaneo e `os.replace`.
- Un log viene scritto solo se c'è almeno uno spostamento, un'eliminazione o una cartella creata/rimossa. `skipped[].reason`: `duplicate`, `in_place`, `sidecar_kept`.
- `deleted` (solo "solo duplicati"): non ripristinabile. Un log con sole eliminazioni non è annullabile (`is_undoable`); se ha anche spostamenti, `undo` li ripristina e riporta `deleted_not_restored`.
- Dopo l'annullamento: `undone: true`, `status: undone` e `undo_report` (solo se non ci sono errori di I/O; altrimenti si può riprovare). `last_log` salta i log annullati o senza nulla da annullare.

## Annullamento in corso (Annulla)
- `cancel_event` (`threading.Event`) è controllato prima di ogni gruppo; un gruppo (principale + sidecar) non si divide mai. Lo spostamento già avviato non viene interrotto. Durante l'anteprima l'interruzione è controllata anche a ogni blocco da 1 MiB mentre si calcola l'hash (`PlanCancelled`): nulla resta a metà e la cache salva comunque i file già completati.
- I file già spostati restano al nuovo posto e sono nel log (`status: cancelled`); la pulizia delle cartelle vuote viene comunque eseguita e registrata. "Annulla ultima operazione" riporta tutto allo stato iniziale.

## GUI
- Import di Tkinter protetto (`TK_AVAILABLE`); senza `python3-tk` o senza display `main()` stampa un messaggio e restituisce 1.
- Scansione, esecuzione e annullamento girano in thread; comunicano con la GUI solo tramite `queue.Queue` svuotata con `after()`. I thread non toccano i widget.
- Icona della finestra: `iconphoto` con i PNG di `fileorganizer/assets/` (se mancano o Tk non li legge, nessun errore).
- Menu "Operazione" (Riordina / Solo duplicati): cambiarlo scarta il piano e aggiorna le azioni offerte (in Riordina: sposta, salta, tieni entrambi, elimina); in "Solo duplicati" la destinazione è disabilitata (si lavora nella cartella di origine). L'eliminazione chiede due conferme.
- Campi "Anni plausibili: da/a" (intervallo non valido = errore e niente anteprima; cambiarlo invalida il piano) e casella "Solo date sospette" (`viewmodel.filter_rows`; l'iid di riga resta l'indice in `plan.entries`); tag arancione `sospetta`; `viewmodel.source_label` per "Fonte data".
- `PreviewWindow` (doppio clic o "Anteprima grafica…" nel menu contestuale): originale a sinistra, copia a destra, azioni, Precedente/Successivo (`viewmodel.duplicate_indices`, `step_index`, `file_info_lines`, `action_sentence`). Un solo thread worker genera le miniature e risponde sulla coda messaggi; "Caricamento…" finché non è pronta, prefetch della coppia successiva.
- "Esegui" abilitato solo con un piano valido; "Interrompi" durante anteprima ed esecuzione; "Annulla ultima operazione" quando `last_log` trova un log.
