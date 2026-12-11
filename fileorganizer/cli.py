"""Interfaccia a riga di comando: `organize` (con anteprima/dry-run) e `undo`.

Codici di uscita: 0 successo, 1 errori durante l'operazione, 2 uso errato.
Tutte le dipendenze di I/O (stdout, input) sono iniettabili per i test.
"""

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import journal
from .executor import execute
from .models import DupAction
from .planner import build_plan, resolve_dest
from .undo import AlreadyUndoneError, undo
from .viewmodel import COLUMNS, format_rows, summary_text

DUP_CHOICES = {"skip": DupAction.SKIP, "move": DupAction.MOVE, "keep": DupAction.KEEP}


def build_parser() -> argparse.ArgumentParser:
    """Costruisce il parser con i sottocomandi `organize` e `undo`."""
    parser = argparse.ArgumentParser(prog="fileorganizer",
                                     description="Ordina foto e video in cartelle ANNO_MESE.")
    sub = parser.add_subparsers(dest="command", required=True)
    org = sub.add_parser("organize", help="ordina i file di una cartella")
    org.add_argument("source", help="cartella di origine")
    org.add_argument("--dest", help="cartella di destinazione (default: l'origine)")
    org.add_argument("--dry-run", action="store_true", help="mostra l'anteprima senza spostare nulla")
    org.add_argument("--duplicates", choices=sorted(DUP_CHOICES), default="skip",
                     help="azione sui duplicati (default: skip)")
    org.add_argument("--yes", action="store_true", help="non chiedere conferma")
    und = sub.add_parser("undo", help="annulla l'ultima operazione")
    group = und.add_mutually_exclusive_group(required=True)
    group.add_argument("--dest", help="destinazione di cui annullare l'ultima operazione")
    group.add_argument("--log", help="file di log specifico da annullare")
    return parser


def _print_preview(plan, out) -> None:
    """Stampa la tabella dell'anteprima: da -> a, fonte, duplicato, stato."""
    print(" | ".join(COLUMNS), file=out)
    for row in format_rows(plan):
        print(" | ".join(row.values), file=out)
    for note in plan.notes:
        print(f"Avviso: {note}", file=out)


def _organize(args, out, err, input_fn) -> int:
    """Sottocomando `organize`: piano, anteprima, conferma, esecuzione, riepilogo."""
    source = Path(args.source).expanduser()
    if not source.is_dir():
        print(f"Errore: cartella di origine non trovata: {source}", file=err)
        return 2
    dest = resolve_dest(source, args.dest)
    action = DUP_CHOICES[args.duplicates]
    plan = build_plan(source, dest, dup_action=action)
    print(f"Azione sui duplicati: {args.duplicates}", file=out)
    _print_preview(plan, out)
    print(summary_text(plan.summary()), file=out)
    if args.dry_run:
        print("Dry-run: nessun file è stato spostato.", file=out)
        return 0
    if not plan.to_move():
        print("Niente da spostare.", file=out)
        return 0
    if not args.yes and input_fn("Procedere con lo spostamento? [s/N] ").strip().lower() not in ("s", "si", "sì", "y", "yes"):
        print("Operazione annullata dall'utente.", file=out)
        return 0
    result = execute(plan)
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
        result = undo(log_path)
    except AlreadyUndoneError as exc:
        print(f"Errore: {exc}", file=err)
        return 2
    print(f"Ripristinati: {result.restored} | Mancanti: {len(result.skipped_missing)} | "
          f"Occupati: {len(result.skipped_busy)} | Errori: {len(result.errors)}", file=out)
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
    return _undo(args, out, err)
