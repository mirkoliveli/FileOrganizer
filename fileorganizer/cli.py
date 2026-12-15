"""Interfaccia a riga di comando: `organize`, `duplicates` (con anteprima/dry-run) e `undo`.

Codici di uscita: 0 successo, 1 errori durante l'operazione, 2 uso errato.
Tutte le dipendenze di I/O (stdout, input) sono iniettabili per i test.
"""

import argparse
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import journal
from .dates import parse_year_interval
from .dedupe import build_dedupe_plan
from .executor import execute
from .models import DupAction
from .planner import build_plan, resolve_dest
from .undo import AlreadyUndoneError, undo
from .progress import ProgressEvent
from .viewmodel import COLUMNS, RateEstimator, format_rows, status_text, summary_text

DUP_CHOICES = {"skip": DupAction.SKIP, "move": DupAction.MOVE, "keep": DupAction.KEEP,
               "delete": DupAction.DELETE}
DEDUPE_CHOICES = {"move": DupAction.MOVE, "delete": DupAction.DELETE}
DELETE_CONFIRM_WORD = "ELIMINA"


def _add_year_options(parser) -> None:
    """Aggiunge `--min-year` / `--max-year` (testo: la validazione è in `parse_year_interval`)."""
    parser.add_argument("--min-year", help="anno minimo plausibile: date precedenti vengono "
                                           "scartate e si passa alla fonte successiva")
    parser.add_argument("--max-year", help="anno massimo plausibile (come --min-year)")


def _years(args, err):
    """(min, max) dagli argomenti, oppure None dopo aver stampato l'errore su `err`."""
    try:
        return parse_year_interval(args.min_year, args.max_year)
    except ValueError as exc:
        print(f"Errore: {exc}", file=err)
        return None


def build_parser() -> argparse.ArgumentParser:
    """Costruisce il parser con i sottocomandi `organize`, `duplicates` e `undo`."""
    parser = argparse.ArgumentParser(prog="fileorganizer",
                                     description="Ordina foto e video in cartelle ANNO_MESE.")
    sub = parser.add_subparsers(dest="command", required=True)
    org = sub.add_parser("organize", help="ordina i file di una cartella")
    org.add_argument("source", help="cartella di origine")
    org.add_argument("--dest", help="cartella di destinazione (default: l'origine)")
    org.add_argument("--dry-run", action="store_true", help="mostra l'anteprima senza spostare nulla")
    org.add_argument("--duplicates", choices=sorted(DUP_CHOICES), default="move",
                     help="azione sui duplicati (default: move = sposta in duplicati/; "
                          "delete = elimina definitivamente)")
    org.add_argument("--yes", action="store_true", help="non chiedere conferma")
    _add_year_options(org)
    dup = sub.add_parser("duplicates",
                         help="cerca e gestisce solo i duplicati (analizza tutta la cartella)")
    dup.add_argument("source", help="cartella da analizzare (anche le sottocartelle gestite)")
    dup.add_argument("--action", choices=sorted(DEDUPE_CHOICES), default="move",
                     help="move = sposta in duplicati/ (default); delete = elimina definitivamente")
    dup.add_argument("--dry-run", action="store_true", help="mostra l'anteprima senza toccare nulla")
    dup.add_argument("--yes", action="store_true", help="non chiedere conferma")
    _add_year_options(dup)
    und = sub.add_parser("undo", help="annulla l'ultima operazione")
    group = und.add_mutually_exclusive_group(required=True)
    group.add_argument("--dest", help="destinazione di cui annullare l'ultima operazione")
    group.add_argument("--log", help="file di log specifico da annullare")
    return parser


class TtyProgress:
    """Avanzamento su stderr, solo se è un terminale; aggiorna una sola riga (`\\r`).

    Limitato a un aggiornamento ogni `interval` secondi; il cambio di fase e il
    completamento della fase vengono sempre mostrati. Chiamare `close()` prima di
    stampare altro, per andare a capo.
    """

    def __init__(self, err, interval: float = 0.5, clock=time.monotonic):
        self._err = err
        self._interval = interval
        self._clock = clock
        self._estimator = RateEstimator()
        self._last = float("-inf")
        self._phase = None
        self._open = False

    @classmethod
    def for_stream(cls, err) -> Optional["TtyProgress"]:
        """Crea l'avanzamento solo se `err` è un terminale, altrimenti None (silenzio)."""
        isatty = getattr(err, "isatty", None)
        return cls(err) if isatty is not None and isatty() else None

    def __call__(self, event: ProgressEvent) -> None:
        """Callback di avanzamento (stesso thread del lavoro)."""
        text = status_text(event, self._estimator)
        phase = (event.phase, event.phase_index)
        now = self._clock()
        changed = phase != self._phase
        finished = event.total > 0 and event.done >= event.total
        if not (changed or finished or now - self._last >= self._interval):
            return
        if changed and self._open:
            print(file=self._err)
        self._phase, self._last, self._open = phase, now, True
        print(f"\r\x1b[K{text}", end="", file=self._err, flush=True)

    def close(self) -> None:
        """Va a capo se una riga di avanzamento è rimasta aperta."""
        if self._open:
            print(file=self._err)
            self._open = False


def _print_preview(plan, out) -> None:
    """Stampa la tabella dell'anteprima: percorso e filename (originale, nuovo), fonte, duplicato, stato.

    I percorsi sono relativi: gli originali all'origine, i nuovi alla destinazione.
    """
    print(f"Origine: {plan.source_root}", file=out)
    print(f"Destinazione: {plan.dest_root}", file=out)
    print(" | ".join(COLUMNS), file=out)
    date_col = COLUMNS.index("Fonte data")
    for row in format_rows(plan):
        values = list(row.values)
        if "sospetta" in row.tags:
            values[date_col] += " (sospetta)"
        print(" | ".join(values), file=out)
    for note in plan.notes:
        print(f"Avviso: {note}", file=out)


def _confirm(action: DupAction, out, input_fn) -> bool:
    """Chiede conferma. Con l'eliminazione dei duplicati serve digitare `ELIMINA`."""
    if action is DupAction.DELETE:
        print("ATTENZIONE: l'eliminazione dei duplicati è definitiva e non si può annullare.",
              file=out)
        return input_fn(f"Digitare {DELETE_CONFIRM_WORD} per confermare: ").strip() == DELETE_CONFIRM_WORD
    return input_fn("Procedere con lo spostamento? [s/N] ").strip().lower() in (
        "s", "si", "sì", "y", "yes")


def _organize(args, out, err, input_fn) -> int:
    """Sottocomando `organize`: piano, anteprima, conferma, esecuzione, riepilogo."""
    source = Path(args.source).expanduser()
    if not source.is_dir():
        print(f"Errore: cartella di origine non trovata: {source}", file=err)
        return 2
    years = _years(args, err)
    if years is None:
        return 2
    dest = resolve_dest(source, args.dest)
    action = DUP_CHOICES[args.duplicates]
    tty = TtyProgress.for_stream(err)
    plan = build_plan(source, dest, dup_action=action, progress_cb=tty,
                      min_year=years[0], max_year=years[1])
    if tty:
        tty.close()
    print(f"Azione sui duplicati: {args.duplicates}", file=out)
    _print_preview(plan, out)
    print(summary_text(plan.summary()), file=out)
    if args.dry_run:
        print("Dry-run: nessun file è stato spostato.", file=out)
        return 0
    if not plan.has_work():
        print("Niente da spostare.", file=out)
        return 0
    if not args.yes and not _confirm(action, out, input_fn):
        print("Operazione annullata dall'utente.", file=out)
        return 0
    tty = TtyProgress.for_stream(err)
    result = execute(plan, progress_cb=tty)
    if tty:
        tty.close()
    print(summary_text(result.summary), file=out)
    if result.log_path:
        print(f"Log: {result.log_path}", file=out)
    for error in result.errors:
        print(f"Errore: {error['path']}: {error['message']}", file=err)
    return 1 if result.errors else 0


def _duplicates(args, out, err, input_fn) -> int:
    """Sottocomando `duplicates`: cerca le copie, anteprima, conferma, sposta o elimina."""
    source = Path(args.source).expanduser()
    if not source.is_dir():
        print(f"Errore: cartella non trovata: {source}", file=err)
        return 2
    years = _years(args, err)
    if years is None:
        return 2
    action = DEDUPE_CHOICES[args.action]
    tty = TtyProgress.for_stream(err)
    plan = build_dedupe_plan(source, action, progress_cb=tty,
                             min_year=years[0], max_year=years[1])
    if tty:
        tty.close()
    print(f"Azione sui duplicati: {args.action}", file=out)
    _print_preview(plan, out)
    print(summary_text(plan.summary()), file=out)
    if args.dry_run:
        print("Dry-run: nessun file è stato toccato.", file=out)
        return 0
    if not plan.has_work():
        print("Niente da fare.", file=out)
        return 0
    if not args.yes and not _confirm(action, out, input_fn):
        print("Operazione annullata dall'utente.", file=out)
        return 0
    tty = TtyProgress.for_stream(err)
    result = execute(plan, progress_cb=tty)
    if tty:
        tty.close()
    print(summary_text(result.summary), file=out)
    if result.log_path:
        print(f"Log: {result.log_path}", file=out)
    for error in result.errors:
        print(f"Errore: {error['path']}: {error['message']}", file=err)
    return 1 if result.errors else 0


def _undo(args, out, err) -> int:
    """Sottocomando `undo`: annulla il log indicato o l'ultimo della destinazione."""
    if args.log:
        log_path = Path(args.log).expanduser()
        if not log_path.is_file():
            print(f"Errore: log non trovato: {log_path}", file=err)
            return 2
    else:
        log_path = journal.last_log(Path(args.dest).expanduser())
        if log_path is None:
            print("Nessuna operazione da annullare.", file=err)
            return 2
    try:
        tty = TtyProgress.for_stream(err)
        try:
            result = undo(log_path, progress_cb=tty)
        finally:
            if tty:
                tty.close()
    except AlreadyUndoneError as exc:
        print(f"Errore: {exc}", file=err)
        return 2
    print(f"Ripristinati: {result.restored} | Mancanti: {len(result.skipped_missing)} | "
          f"Occupati: {len(result.skipped_busy)} | Errori: {len(result.errors)}", file=out)
    if result.deleted_not_restored:
        print(f"Attenzione: {result.deleted_not_restored} file eliminati non sono "
              f"ripristinabili.", file=err)
    for path in result.skipped_missing:
        print(f"Saltato (file mancante): {path}", file=err)
    for path in result.skipped_busy:
        print(f"Saltato (originale occupato): {path}", file=err)
    for error in result.errors:
        print(f"Errore: {error['path']}: {error['message']}", file=err)
    return 0 if result.ok else 1


def main(argv: Optional[List[str]] = None, out=None, err=None, input_fn=input) -> int:
    """Punto di ingresso CLI; restituisce il codice di uscita."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.command == "organize":
        return _organize(args, out, err, input_fn)
    if args.command == "duplicates":
        return _duplicates(args, out, err, input_fn)
    return _undo(args, out, err)
