"""Interfaccia grafica Tkinter: involucro sottile sopra il nucleo logico.

Regole di progetto:
- L'import di Tkinter è protetto: senza `python3-tk` (o senza display) il modulo si
  importa lo stesso e `main()` stampa un messaggio chiaro, senza traceback.
- Scansione, esecuzione e annullamento girano in thread di lavoro; i thread non toccano
  mai i widget: inviano messaggi a una `queue.Queue` che la GUI svuota con `after()`.
- Flusso obbligatorio: Anteprima -> conferma -> Esegui. "Esegui" resta disabilitato
  finché non esiste un piano valido; cambiare origine/destinazione/operazione invalida il piano.
- Due operazioni: "Riordina" (cartelle ANNO_MESE) e "Solo duplicati" (cerca e gestisce
  solo le copie; l'eliminazione chiede una doppia conferma ed è definitiva).
"""

import queue
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import List, Optional

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    TK_AVAILABLE = True
except ImportError:  # python3-tk non installato
    tk = ttk = filedialog = messagebox = None
    TK_AVAILABLE = False

from . import journal
from .dates import parse_year_interval
from .dedupe import build_dedupe_plan
from .executor import execute
from .models import MODE_DUPLICATES, MODE_ORGANIZE, DupAction
from .planner import (PlanCancelled, build_plan, resolve_dest, set_entry_action,
                      set_global_action)
from .thumbnails import ThumbnailCache
from .undo import undo
from .viewmodel import (ACTION_LABELS, COLUMNS, MODE_LABELS, RateEstimator, action_sentence,
                        available_actions, duplicate_indices, file_info_lines, filter_rows,
                        step_index, format_rows, progress_fraction, status_text,
                        format_size, summary_text)

UNAVAILABLE_MSG = ("Tkinter non disponibile (installare python3-tk) "
                   "oppure nessun display raggiungibile. In alternativa usare la CLI: "
                   "python3 -m fileorganizer organize --help")
POLL_MS = 100
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
ICON_SIZES = (256, 128, 64, 48, 32)
LABEL_TO_ACTION = {label: action for action, label in ACTION_LABELS.items()}
LABEL_TO_MODE = {label: mode for mode, label in MODE_LABELS.items()}
DEFAULT_LABEL = "Predefinito (globale)"


def icon_paths() -> List[Path]:
    """Percorsi dei PNG dell'icona (dal più grande al più piccolo) che esistono davvero."""
    return [path for path in (ASSETS_DIR / f"icon_{size}.png" for size in ICON_SIZES)
            if path.is_file()]


class App:
    """Finestra principale. Tiene lo stato (piano, thread attivo) e collega i widget al nucleo."""

    def __init__(self, root):
        """Costruisce i widget e avvia il polling della coda messaggi.

        `root`: finestra `tk.Tk` già creata.
        """
        self.root = root
        self._icons: list = []  # riferimenti: Tk scarta le immagini non referenziate
        self._set_icon()
        self.plan = None
        self.busy: Optional[str] = None  # None | "plan" | "exec" | "undo"
        self.cancel_event = threading.Event()
        self.messages: "queue.Queue" = queue.Queue()
        self.source_var = tk.StringVar()
        self.dest_var = tk.StringVar()
        self.mode_var = tk.StringVar(value=MODE_LABELS[MODE_ORGANIZE])
        self.dup_var = tk.StringVar(value=ACTION_LABELS[DupAction.MOVE])
        self.min_year_var = tk.StringVar()
        self.max_year_var = tk.StringVar()
        self.only_suspicious_var = tk.BooleanVar(value=False)
        self._estimator = RateEstimator()
        self._bar_indeterminate = False
        self.thumbs = ThumbnailCache()
        self._preview_win: Optional["PreviewWindow"] = None
        self._ffmpeg_warned = False
        self.status_var = tk.StringVar(value="Scegliere la cartella di origine.")
        self._build()
        self.source_var.trace_add("write", self._on_paths_changed)
        self.dest_var.trace_add("write", self._on_paths_changed)
        self.min_year_var.trace_add("write", self._on_interval_changed)
        self.max_year_var.trace_add("write", self._on_interval_changed)
        self._refresh_buttons()
        self.root.after(POLL_MS, self._poll)

    def _set_icon(self) -> None:
        """Imposta l'icona della finestra; se i file mancano o Tk non li legge, non fa nulla."""
        try:
            self._icons = [tk.PhotoImage(file=str(path)) for path in icon_paths()]
            if self._icons:
                self.root.iconphoto(True, *self._icons)
        except tk.TclError:
            self._icons = []

    # ---- costruzione widget -------------------------------------------------
    def _build(self) -> None:
        """Crea campi, pulsanti, tabella di anteprima e barra di avanzamento."""
        self.root.title("FileOrganizer")
        self.root.geometry("1300x560")
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="Origine (obbligatoria):").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.source_var).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(top, text="Sfoglia…", command=lambda: self._browse(self.source_var)).grid(row=0, column=2)
        ttk.Label(top, text="Destinazione (opzionale):").grid(row=1, column=0, sticky="w")
        self.dest_entry = ttk.Entry(top, textvariable=self.dest_var)
        self.dest_entry.grid(row=1, column=1, sticky="ew", padx=4)
        self.dest_btn = ttk.Button(top, text="Sfoglia…", command=lambda: self._browse(self.dest_var))
        self.dest_btn.grid(row=1, column=2)
        ttk.Label(top, text="Vuoto = cartella di origine").grid(row=2, column=1, sticky="w", padx=4)

        bar = ttk.Frame(self.root, padding=(8, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text="Operazione:").pack(side="left")
        self.mode_box = ttk.Combobox(bar, textvariable=self.mode_var, state="readonly",
                                     values=list(LABEL_TO_MODE), width=16)
        self.mode_box.pack(side="left", padx=4)
        self.mode_box.bind("<<ComboboxSelected>>", self._on_mode_changed)
        ttk.Label(bar, text="Duplicati:").pack(side="left", padx=(8, 0))
        self.dup_box = ttk.Combobox(bar, textvariable=self.dup_var, state="readonly",
                                    values=self._action_labels(MODE_ORGANIZE), width=24)
        self.dup_box.pack(side="left", padx=4)
        self.dup_box.bind("<<ComboboxSelected>>", self._on_global_action)
        ttk.Label(bar, text="Anni plausibili: da").pack(side="left", padx=(8, 0))
        self.min_year_entry = ttk.Entry(bar, textvariable=self.min_year_var, width=6)
        self.min_year_entry.pack(side="left", padx=2)
        ttk.Label(bar, text="a").pack(side="left")
        self.max_year_entry = ttk.Entry(bar, textvariable=self.max_year_var, width=6)
        self.max_year_entry.pack(side="left", padx=2)
        self.preview_btn = ttk.Button(bar, text="Anteprima", command=self._start_preview)
        self.preview_btn.pack(side="left", padx=4)
        self.run_btn = ttk.Button(bar, text="Esegui", command=self._confirm_and_run)
        self.run_btn.pack(side="left", padx=4)
        self.cancel_btn = ttk.Button(bar, text="Interrompi", command=self._cancel_running)
        self.cancel_btn.pack(side="left", padx=4)
        # Seconda riga: filtro e annullamento, così la barra non esce dalla finestra.
        bar2 = ttk.Frame(self.root, padding=(8, 4, 8, 0))
        bar2.pack(fill="x")
        ttk.Checkbutton(bar2, text="Solo date sospette", variable=self.only_suspicious_var,
                        command=self._fill_tree).pack(side="left")
        self.undo_btn = ttk.Button(bar2, text="Annulla ultima operazione", command=self._confirm_undo)
        self.undo_btn.pack(side="right")

        frame = ttk.Frame(self.root, padding=8)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="headings", selectmode="browse")
        # Percorsi e filename si allargano con la finestra; le altre colonne restano fisse.
        layout = ((170, True), (150, True), (170, True), (150, True),
                  (190, False), (320, False), (150, False))
        for name, (width, stretch) in zip(COLUMNS, layout):
            self.tree.heading(name, text=name)
            self.tree.column(name, width=width, anchor="w", stretch=stretch)
        self.tree.tag_configure("dup", background="#fff3cd")
        self.tree.tag_configure("senzadata", background="#f8d7da")
        self.tree.tag_configure("sospetta", background="#ffd8a8")
        self.tree.tag_configure("elimina", background="#f5b7b1")
        vscroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hscroll = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<Button-3>", self._row_menu)
        self.tree.bind("<Double-1>", self._on_double_click)

        foot = ttk.Frame(self.root, padding=8)
        foot.pack(fill="x")
        self.progress = ttk.Progressbar(foot, mode="determinate")
        self.progress.pack(fill="x")
        ttk.Label(foot, textvariable=self.status_var).pack(anchor="w")

    # ---- stato e pulsanti ---------------------------------------------------
    def _mode(self) -> str:
        """Modalità scelta: `organize` o `duplicates`."""
        return LABEL_TO_MODE[self.mode_var.get()]

    @staticmethod
    def _action_labels(mode: str) -> list:
        """Etichette delle azioni sui duplicati disponibili nella modalità."""
        return [ACTION_LABELS[action] for action in available_actions(mode)]

    def _dest(self):
        """Destinazione effettiva o None senza origine.

        In "Solo duplicati" non c'è destinazione separata: si lavora nella cartella di origine.
        """
        source = self.source_var.get().strip()
        if not source:
            return None
        if self._mode() == MODE_DUPLICATES:
            return resolve_dest(source, None)
        return resolve_dest(source, self.dest_var.get())

    def _refresh_buttons(self) -> None:
        """Abilita/disabilita i pulsanti in base a origine, piano e attività in corso."""
        idle = self.busy is None
        self.preview_btn.state(["!disabled"] if idle and self.source_var.get().strip() else ["disabled"])
        can_run = idle and self.plan is not None and self.plan.has_work()
        self.run_btn.state(["!disabled"] if can_run else ["disabled"])
        self.cancel_btn.state(["!disabled"] if self.busy in ("plan", "exec") else ["disabled"])
        dest = self._dest()
        can_undo = idle and dest is not None and journal.last_log(dest) is not None
        self.undo_btn.state(["!disabled"] if can_undo else ["disabled"])
        self.dup_box.state(["!disabled"] if idle else ["disabled"])
        for entry in (self.min_year_entry, self.max_year_entry):
            entry.state(["!disabled"] if idle else ["disabled"])
        self.mode_box.state(["!disabled"] if idle else ["disabled"])
        free_dest = idle and self._mode() == MODE_ORGANIZE
        self.dest_entry.state(["!disabled"] if free_dest else ["disabled"])
        self.dest_btn.state(["!disabled"] if free_dest else ["disabled"])

    def _on_mode_changed(self, _event=None) -> None:
        """Cambio operazione: azioni sui duplicati della nuova modalità, piano scartato."""
        labels = self._action_labels(self._mode())
        self.dup_box.configure(values=labels)
        self.dup_var.set(labels[0])
        self.plan = None
        self._fill_tree()
        self.status_var.set("Operazione cambiata: generare una nuova anteprima.")
        self._refresh_buttons()

    def _on_paths_changed(self, *_args) -> None:
        """Cambiando origine/destinazione il piano non è più valido: serve una nuova anteprima."""
        if self.busy is None:
            self.plan = None
            self._fill_tree()
            self.status_var.set("Percorsi cambiati: generare una nuova anteprima.")
        self._refresh_buttons()

    def _on_interval_changed(self, *_args) -> None:
        """Cambiando l'intervallo di anni il piano non è più valido, come per i percorsi."""
        if self.busy is None and self.plan is not None:
            self.plan = None
            self._fill_tree()
            self.status_var.set("Intervallo anni cambiato: generare una nuova anteprima.")
        self._refresh_buttons()

    def _browse(self, var) -> None:
        """Apre il selettore cartella e scrive il risultato nella variabile."""
        chosen = filedialog.askdirectory(initialdir=var.get() or None)
        if chosen:
            var.set(chosen)

    # ---- anteprima ----------------------------------------------------------
    def _fill_tree(self) -> None:
        """Ricarica la tabella dal piano corrente (vuota se non c'è piano)."""
        self.tree.delete(*self.tree.get_children())
        if self.plan is None:
            return
        for index, row in filter_rows(format_rows(self.plan), self.only_suspicious_var.get()):
            self.tree.insert("", "end", iid=str(index), values=row.values, tags=row.tags)

    def _start_worker(self, kind: str, task) -> None:
        """Avvia `task(messages)` in un thread; ogni errore diventa un messaggio ("error", testo)."""
        self.busy = kind
        self._estimator = RateEstimator()
        self._set_bar_indeterminate(False)
        self.progress.configure(value=0)
        self._refresh_buttons()

        def runner():
            try:
                task()
            except Exception as exc:  # il thread non deve mai morire in silenzio
                self.messages.put(("error", str(exc)))

        threading.Thread(target=runner, daemon=True).start()

    def _progress_cb(self, event) -> None:
        """Callback dei thread: inoltra l'evento alla coda (nessun widget toccato)."""
        self.messages.put(("progress", event))

    def _set_bar_indeterminate(self, on: bool) -> None:
        """Barra a scorrimento (fase di durata ignota) oppure determinata."""
        if on and not self._bar_indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(50)
        elif not on and self._bar_indeterminate:
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self._bar_indeterminate = on

    def _start_preview(self) -> None:
        """Calcola il piano in un thread (scansione, date, hash)."""
        source = self.source_var.get().strip()
        dest = self._dest()
        action = LABEL_TO_ACTION[self.dup_var.get()]
        mode = self._mode()
        try:
            min_year, max_year = parse_year_interval(self.min_year_var.get(),
                                                     self.max_year_var.get())
        except ValueError as exc:
            messagebox.showerror("Anni plausibili", str(exc))
            self.status_var.set(str(exc))
            return
        self.cancel_event = threading.Event()
        cancel = self.cancel_event
        self.status_var.set("Scansione in corso…")

        def task():
            try:
                if mode == MODE_DUPLICATES:
                    plan = build_dedupe_plan(source, action, progress_cb=self._progress_cb,
                                             cancel_event=cancel,
                                             min_year=min_year, max_year=max_year)
                else:
                    plan = build_plan(source, dest, dup_action=action,
                                      progress_cb=self._progress_cb, cancel_event=cancel,
                                      min_year=min_year, max_year=max_year)
            except PlanCancelled:
                self.messages.put(("plan_cancelled",))
                return
            self.messages.put(("plan", plan))

        self._start_worker("plan", task)

    def _on_global_action(self, _event=None) -> None:
        """Cambia l'azione globale sui duplicati e aggiorna l'anteprima."""
        if self.plan is not None:
            set_global_action(self.plan, LABEL_TO_ACTION[self.dup_var.get()])
            self._fill_tree()
            self._refresh_buttons()

    def _row_menu(self, event) -> None:
        """Menu contestuale: azione specifica per un file duplicato."""
        iid = self.tree.identify_row(event.y)
        if not iid or self.plan is None or self.busy:
            return
        entry = self.plan.entries[int(iid)]
        if not (entry.is_duplicate and entry.role == "main"):
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=DEFAULT_LABEL, command=lambda: self._set_row_action(entry, None))
        for action in available_actions(self.plan.mode):
            menu.add_command(label=ACTION_LABELS[action],
                             command=lambda a=action: self._set_row_action(entry, a))
        menu.add_separator()
        menu.add_command(label="Anteprima grafica…",
                         command=lambda: self._open_preview(int(iid)))
        menu.tk_popup(event.x_root, event.y_root)

    def _on_double_click(self, event) -> None:
        """Doppio clic su un duplicato: apre l'anteprima grafica."""
        iid = self.tree.identify_row(event.y)
        if iid and self.plan is not None and not self.busy:
            entry = self.plan.entries[int(iid)]
            if entry.is_duplicate and entry.role == "main":
                self._open_preview(int(iid))

    def _open_preview(self, index: int) -> None:
        """Apre (o riusa) la finestra di anteprima grafica sulla riga `index`."""
        if self._preview_win is not None and self._preview_win.alive():
            self._preview_win.show(index)
            self._preview_win.top.lift()
            return
        self._preview_win = PreviewWindow(self, index)

    def _set_row_action(self, entry, action) -> None:
        """Applica l'azione al singolo duplicato e ricalcola l'anteprima."""
        set_entry_action(self.plan, entry, action)
        self._fill_tree()
        self._refresh_buttons()

    # ---- esecuzione ---------------------------------------------------------
    def _confirm_and_run(self) -> None:
        """Chiede conferma (mostrando i conteggi) e avvia l'esecuzione in un thread."""
        if self.plan is None or not self.plan.has_work():
            return
        if not self._confirmed(self.plan):
            return
        self.cancel_event = threading.Event()
        plan, cancel = self.plan, self.cancel_event
        self.status_var.set("Elaborazione in corso…")

        def task():
            result = execute(plan, progress_cb=self._progress_cb, cancel_event=cancel)
            self.messages.put(("exec", result))

        self._start_worker("exec", task)

    @staticmethod
    def _confirmed(plan) -> bool:
        """Conferma prima di toccare i file. Con eliminazioni la conferma è doppia."""
        summary = plan.summary()
        if not summary["eliminati"]:
            return messagebox.askyesno("Conferma", "Eseguire lo spostamento?\n\n"
                                       + summary_text(summary))
        if not messagebox.askyesno(
                "Conferma eliminazione",
                f"Verranno eliminati definitivamente {summary['eliminati']} file "
                f"(spazio recuperato: {format_size(summary['spazio'])}).\n\n"
                "Prima di ogni eliminazione si ricontrolla byte per byte che esista "
                "ancora una copia identica.\n\n" + summary_text(summary) + "\n\nContinuare?",
                icon="warning"):
            return False
        return messagebox.askyesno(
            "Ultima conferma",
            "L'eliminazione è DEFINITIVA e NON si può annullare.\n"
            "I file non finiscono nel cestino.\n\nEliminare davvero?",
            icon="warning", default="no")

    def _cancel_running(self) -> None:
        """Pulsante Interrompi: ferma anteprima o esecuzione prima del prossimo file/gruppo."""
        if self.busy in ("plan", "exec"):
            self.cancel_event.set()
            self.status_var.set("Interruzione in corso…")
            self.cancel_btn.state(["disabled"])

    # ---- annulla ultima operazione -------------------------------------------
    def _confirm_undo(self) -> None:
        """Chiede conferma e annulla l'ultima operazione della destinazione corrente."""
        dest = self._dest()
        log_path = journal.last_log(dest) if dest else None
        if log_path is None:
            return
        if not messagebox.askyesno("Annulla ultima operazione",
                                   f"Riportare i file ai percorsi originali?\n\n{log_path.name}"):
            return
        self.status_var.set("Annullamento in corso…")

        def task():
            self.messages.put(("undo", undo(log_path, progress_cb=self._progress_cb)))

        self._start_worker("undo", task)

    # ---- coda messaggi ------------------------------------------------------
    def _poll(self) -> None:
        """Svuota la coda dei messaggi dei thread e aggiorna i widget (solo dal thread GUI)."""
        try:
            while True:
                self._handle(self.messages.get_nowait())
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._poll)

    def _handle(self, message) -> None:
        """Gestisce un messaggio: avanzamento, piano pronto, esecuzione/annullamento finiti, errore."""
        kind = message[0]
        if kind == "progress":
            event = message[1]
            self.status_var.set(status_text(event, self._estimator))
            if event.total == 0:
                self._set_bar_indeterminate(True)
            else:
                self._set_bar_indeterminate(False)
                self.progress.configure(maximum=1000, value=int(progress_fraction(event) * 1000))
            return
        if kind == "thumb":
            if self._preview_win is not None and self._preview_win.alive():
                self._preview_win.on_thumb(message[1])
            return
        self.busy = None
        if kind == "plan":
            self.plan = message[1]
            self._fill_tree()
            notes = " ".join(self.plan.notes)
            self.status_var.set(summary_text(self.plan.summary()) + (f"  |  {notes}" if notes else ""))
        elif kind == "plan_cancelled":
            self.plan = None
            self._fill_tree()
            self.status_var.set("Anteprima interrotta. Nessun file è stato toccato.")
        elif kind == "exec":
            result = message[1]
            title = "Operazione interrotta" if result.cancelled else "Operazione completata"
            messagebox.showinfo(title, summary_text(result.summary)
                                + ("\n\nI file già spostati o eliminati restano come sono (vedi log)."
                                   if result.cancelled else ""))
            self.plan = None
            self._fill_tree()
            self.status_var.set(title + ". Generare una nuova anteprima per continuare.")
        elif kind == "undo":
            result = message[1]
            messagebox.showinfo("Annullamento completato",
                                f"Ripristinati: {result.restored}\n"
                                f"Mancanti: {len(result.skipped_missing)}\n"
                                f"Originale occupato: {len(result.skipped_busy)}\n"
                                f"Errori: {len(result.errors)}"
                                + (f"\nEliminati e non ripristinabili: {result.deleted_not_restored}"
                                   if result.deleted_not_restored else ""))
            self.plan = None
            self._fill_tree()
            self.status_var.set("Annullamento terminato.")
        elif kind == "error":
            messagebox.showerror("Errore", message[1])
            self.status_var.set("Errore: " + message[1])
        self._set_bar_indeterminate(False)
        self.progress.configure(value=0)
        self._refresh_buttons()


class PreviewWindow:
    """Finestra affiancata: originale a sinistra, copia a destra, con miniature.

    Le miniature si generano in un unico thread di lavoro (I/O sequenziale, adatto ai
    dischi meccanici); il thread non tocca widget: segnala con un messaggio in coda.
    """

    def __init__(self, app: "App", index: int):
        self.app = app
        self.index = index
        self.photos: dict = {}  # riferimenti: Tk scarta le PhotoImage non referenziate
        self.requests: "queue.Queue" = queue.Queue()
        self.top = tk.Toplevel(app.root)
        self.top.title("Anteprima duplicato")
        self.top.transient(app.root)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.bind("<Left>", lambda _e: self.step(-1))
        self.top.bind("<Right>", lambda _e: self.step(1))
        self.panels = []
        sides = ttk.Frame(self.top, padding=8)
        sides.pack(fill="both", expand=True)
        for col, title in enumerate(("Originale", "Copia (duplicato)")):
            sides.columnconfigure(col, weight=1)
            box = ttk.LabelFrame(sides, text=title, padding=6)
            box.grid(row=0, column=col, sticky="nsew", padx=4)
            image = ttk.Label(box, text="Caricamento…", anchor="center", width=45)
            image.pack()
            info = ttk.Label(box, justify="left", wraplength=340)
            info.pack(anchor="w", pady=(6, 0))
            self.panels.append((image, info))
        self.action_label = ttk.Label(self.top, wraplength=700, padding=(8, 0))
        self.action_label.pack(anchor="w")
        self.notice = ttk.Label(self.top, padding=(8, 0), foreground="#856404")
        self.notice.pack(anchor="w")
        buttons = ttk.Frame(self.top, padding=8)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="<< Precedente", command=lambda: self.step(-1)).pack(side="left")
        ttk.Button(buttons, text="Successivo >>", command=lambda: self.step(1)).pack(side="left", padx=4)
        ttk.Button(buttons, text="Chiudi", command=self.close).pack(side="right")
        self.actions = ttk.Frame(self.top, padding=(8, 0, 8, 8))
        self.actions.pack(fill="x")
        ttk.Button(self.actions, text=DEFAULT_LABEL,
                   command=lambda: self.apply(None)).pack(side="left", padx=2)
        for action in available_actions(app.plan.mode):
            ttk.Button(self.actions, text=ACTION_LABELS[action],
                       command=lambda a=action: self.apply(a)).pack(side="left", padx=2)
        threading.Thread(target=self._worker, daemon=True).start()
        self.show(index)
        self.top.focus_set()

    def alive(self) -> bool:
        """True finché la finestra esiste."""
        return self.top is not None and bool(self.top.winfo_exists())

    def close(self) -> None:
        """Chiude la finestra e ferma il thread di lavoro."""
        self.requests.put(None)
        self.top.destroy()
        self.app._preview_win = None

    def _worker(self) -> None:
        """Thread: genera le miniature richieste, una alla volta, e avvisa la GUI."""
        while True:
            path = self.requests.get()
            if path is None:
                return
            try:
                self.app.thumbs.get(path)
            except Exception:  # mai morire in silenzio: il segnaposto lo gestisce la GUI
                pass
            self.app.messages.put(("thumb", path))

    def _indices(self) -> list:
        """Righe duplicate navigabili, rispettando il filtro attivo."""
        return duplicate_indices(self.app.plan, self.app.only_suspicious_var.get())

    def step(self, direction: int) -> None:
        """Passa al duplicato precedente/successivo."""
        target = step_index(self._indices(), self.index, direction)
        if target is not None:
            self.show(target)

    def apply(self, action) -> None:
        """Imposta l'azione della copia corrente e aggiorna tabella e finestra."""
        entry = self.app.plan.entries[self.index]
        self.app._set_row_action(entry, action)
        self.show(self.index)

    @staticmethod
    def _date_text(path: Path, entry) -> str:
        """Data della voce di piano, o data di modifica del file se non nota."""
        if entry is not None and entry.date is not None:
            return entry.date.strftime("%Y-%m-%d %H:%M:%S")
        try:
            return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S") + " (modifica)"
        except OSError:
            return "n/d"

    def _size(self, path: Path, entry) -> int:
        """Dimensione dal piano se nota, altrimenti dal file."""
        if entry is not None and entry.size:
            return entry.size
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def show(self, index: int) -> None:
        """Mostra la coppia della riga `index` (miniature in cache subito, altre in attesa)."""
        plan = self.app.plan
        self.index = index
        copy = plan.entries[index]
        orig_path = copy.duplicate_of
        orig = next((e for e in plan.entries if e.source == orig_path and e.role == "main"), None)
        self.paths = (orig_path, copy.source)
        self.entries = (orig, copy)
        roots = (plan.source_root, plan.dest_root)
        pos = self._indices().index(index) + 1 if index in self._indices() else 0
        self.top.title(f"Anteprima duplicato {pos}/{len(self._indices())}")
        for (image, info), path, entry in zip(self.panels, self.paths, self.entries):
            info.configure(text="\n".join(file_info_lines(
                path, self._size(path, entry), self._date_text(path, entry), "", *roots)))
            self._paint(path)
        self.action_label.configure(text=action_sentence(copy))
        # prefetch della coppia successiva, solo se già non in cache
        nxt = step_index(self._indices(), index, 1)
        for path in self.paths:
            if self.app.thumbs.peek(path) is None:
                self.requests.put(path)
        if nxt is not None:
            nxt_entry = plan.entries[nxt]
            for path in (nxt_entry.duplicate_of, nxt_entry.source):
                if path is not None and self.app.thumbs.peek(path) is None:
                    self.requests.put(path)

    def _paint(self, path: Path) -> None:
        """Mostra la miniatura se pronta, altrimenti "Caricamento…"."""
        slot = self.paths.index(path) if path in self.paths else None
        if slot is None:
            return
        image, info = self.panels[slot]
        thumb = self.app.thumbs.peek(path)
        if thumb is None:
            image.configure(image="", text="Caricamento…")
            return
        photo = tk.PhotoImage(data=thumb.png)
        self.photos[slot] = photo
        image.configure(image=photo, text="")
        lines = info.cget("text").split("\n")
        lines = [ln for ln in lines if not ln.startswith("Risoluzione")]
        lines.append(f"Risoluzione: {thumb.resolution or 'n/d'}")
        if thumb.placeholder:
            lines.append(thumb.note)
        info.configure(text="\n".join(lines))
        if thumb.ffmpeg_missing and not self.app._ffmpeg_warned:
            self.app._ffmpeg_warned = True
            self.notice.configure(text="ffmpeg non è installato: le anteprime dei video non sono disponibili.")

    def on_thumb(self, path: Path) -> None:
        """Una miniatura è pronta: la mostra se appartiene alla coppia visibile."""
        if path in self.paths:
            self._paint(path)


def main() -> int:
    """Avvia la GUI. Restituisce 1 con messaggio se Tkinter o il display mancano."""
    if not TK_AVAILABLE:
        print(UNAVAILABLE_MSG, file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except tk.TclError:
        print(UNAVAILABLE_MSG, file=sys.stderr)
        return 1
    App(root)
    root.mainloop()
    return 0
