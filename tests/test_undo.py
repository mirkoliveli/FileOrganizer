"""Test dell'annullamento: round trip, cancellazione parziale, conflitti, doppio undo."""

import threading
from datetime import datetime

import pytest

from fileorganizer import journal
from fileorganizer.executor import execute
from fileorganizer.planner import build_plan
from fileorganizer.undo import AlreadyUndoneError, undo

from .conftest import fake_resolver, make_tree, snapshot

D = datetime
DATES = {"IMG_1.jpg": D(2023, 4, 15, 10, 0, 0), "IMG_2.jpg": D(2023, 4, 15, 11, 0, 0),
         "v.mp4": D(2022, 1, 2, 3, 4, 5)}
FILES = {"a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x", "a/b/IMG_2.jpg": "2", "c/v.mp4": "v",
         "c/sconosciuto.jpg": "s", "d/": "", "vuota/": "", "tieni/note.txt": "n"}


def organize(tree, **kwargs):
    plan = build_plan(tree, resolver=fake_resolver(DATES))
    return execute(plan, **kwargs)


def test_round_trip_riporta_lo_stato_iniziale_cartelle_vuote_comprese(tree):
    make_tree(tree, FILES)
    before = snapshot(tree)
    result = organize(tree)
    assert snapshot(tree) != before
    outcome = undo(result.log_path)
    assert outcome.ok and outcome.restored == 5
    assert snapshot(tree) == before


def test_round_trip_con_destinazione_separata(tree, tmp_path):
    make_tree(tree, FILES)
    before = snapshot(tree)
    out = tmp_path / "out"
    execute(build_plan(tree, out, resolver=fake_resolver(DATES)))
    undo(journal.last_log(out))
    assert snapshot(tree) == before
    assert snapshot(out) == ({}, set())                  # cartelle create rimosse (log escluso)


def test_undo_dopo_esecuzione_interrotta_riporta_lo_stato_iniziale(tree):
    make_tree(tree, FILES)
    before = snapshot(tree)
    cancel = threading.Event()
    result = organize(tree, cancel_event=cancel, progress_cb=lambda *a: cancel.set())
    assert result.cancelled
    undo(result.log_path)
    assert snapshot(tree) == before


def test_file_spostato_mancante_viene_segnalato_e_saltato(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1", "b/IMG_2.jpg": "2"})
    result = organize(tree)
    (tree / "2023_04/2023_04_15.jpg").unlink()
    outcome = undo(result.log_path)
    assert outcome.skipped_missing == [str(tree / "2023_04/2023_04_15.jpg")]
    assert outcome.restored == 1 and (tree / "b/IMG_2.jpg").read_text() == "2"


def test_originale_occupato_non_viene_sovrascritto(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1"})
    result = organize(tree)
    make_tree(tree, {"a/IMG_1.jpg": "OCCUPANTE"})
    outcome = undo(result.log_path)
    assert outcome.skipped_busy == [str(tree / "a/IMG_1.jpg")]
    assert (tree / "a/IMG_1.jpg").read_text() == "OCCUPANTE"
    assert (tree / "2023_04/2023_04_15.jpg").read_text() == "1"      # il file spostato resta


def test_cartella_di_destinazione_con_altro_contenuto_non_viene_rimossa(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1"})
    result = organize(tree)
    make_tree(tree, {"2023_04/estraneo.txt": "e"})
    undo(result.log_path)
    assert (tree / "2023_04/estraneo.txt").exists()
    assert (tree / "a/IMG_1.jpg").exists()


def test_log_marcato_annullato_last_log_lo_salta_e_secondo_undo_rifiutato(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1"})
    result = organize(tree)
    undo(result.log_path)
    log = journal.read_log(result.log_path)
    assert log["undone"] is True and log["status"] == "undone"
    assert log["undo_report"]["restored"] == 1
    assert journal.last_log(tree) is None
    with pytest.raises(AlreadyUndoneError):
        undo(result.log_path)


def test_log_non_marcato_se_ci_sono_errori_di_io(tree, monkeypatch):
    make_tree(tree, {"a/IMG_1.jpg": "1"})
    result = organize(tree)

    def broken(src, dst):
        raise PermissionError("negato")
    monkeypatch.setattr("fileorganizer.undo.shutil.move", broken)
    outcome = undo(result.log_path)
    assert not outcome.ok and outcome.errors[0]["message"] == "negato"
    assert journal.read_log(result.log_path)["undone"] is False
    assert journal.last_log(tree) == result.log_path          # si può riprovare
