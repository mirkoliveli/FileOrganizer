"""Avvio con `python -m fileorganizer`: senza argomenti apre la GUI, altrimenti la CLI."""

import sys

from . import cli, gui


def run() -> int:
    """Sceglie GUI o CLI in base agli argomenti e restituisce il codice di uscita."""
    if len(sys.argv) > 1:
        return cli.main(sys.argv[1:])
    return gui.main()


if __name__ == "__main__":
    sys.exit(run())
