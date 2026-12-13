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
from .dedupe import build_dedupe_plan
from .executor import execute
from .models import MODE_DUPLICATES, MODE_ORGANIZE, DupAction
from .planner import (PlanCancelled, build_plan, resolve_dest, set_entry_action,
                      set_global_action)
from .undo import undo
from .viewmodel import (ACTION_LABELS, COLUMNS, MODE_LABELS, RateEstimator, available_actions,
                        format_rows, progress_fraction, status_text,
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
        self._estimator = RateEstimator()
        self._bar_indeterminate = False
        self.status_var = tk.StringVar(value="Scegliere la cartella di origine.")
        self._build()
        self.source_var.trace_add("write", self._on_paths_changed)
        self.dest_var.trace_add("write", self._on_paths_changed)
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
        self.preview_btn = ttk.Button(bar, text="Anteprima", command=self._start_preview)
        self.preview_btn.pack(side="left", padx=4)
        self.run_btn = ttk.Button(bar, text="Esegui", command=self._confirm_and_run)
        self.run_btn.pack(side="left", padx=4)
        self.cancel_btn = ttk.Button(bar, text="Interrompi", command=self._cancel_running)
        self.cancel_btn.pack(side="left", padx=4)
        self.undo_btn = ttk.Button(bar, text="Annulla ultima operazione", command=self._confirm_undo)
        self.undo_btn.pack(side="right", padx=4)

        frame = ttk.Frame(self.root, padding=8)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="headings", selectmode="browse")
        # Percorsi e filename si allargano con la finestra; le altre colonne restano fisse.
        layout = ((170, True), (150, True), (170, True), (150, True),
                  (100, False), (320, False), (150, False))
        for name, (width, stretch) in zip(COLUMNS, layout):
            self.tree.heading(name, text=name)
            self.tree.column(name, width=width, anchor="w", stretch=stretch)
        self.tree.tag_configure("dup", background="#fff3cd")
        self.tree.tag_configure("senzadata", background="#f8d7da")
        self.tree.tag_configure("elimina", background="#f5b7b1")
        vscroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hscroll = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<Button-3>", self._row_menu)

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
        for index, row in enumerate(format_rows(self.plan)):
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
        self.cancel_event = threading.Event()
        cancel = self.cancel_event
        self.status_var.set("Scansione in corso…")

        def task():
            try:
                if mode == MODE_DUPLICATES:
                    plan = build_dedupe_plan(source, action, progress_cb=self._progress_cb,
                                             cancel_event=cancel)
                else:
                    plan = build_plan(source, dest, dup_action=action,
                                      progress_cb=self._progress_cb, cancel_event=cancel)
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
        menu.tk_popup(event.x_root, event.y_root)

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
