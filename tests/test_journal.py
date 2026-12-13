"""Test del formato e della gestione dei log JSON."""

import json
from datetime import datetime

from fileorganizer import journal

STARTED = datetime(2024, 1, 2, 3, 4, 5, 999)


def test_schema_iniziale_del_log(tmp_path):
    data = journal.new_log_data(tmp_path / "src", tmp_path / "dst", STARTED, {"duplicates": "skip"})
    assert set(data) == {"version", "run_id", "started_at", "finished_at", "status", "source_root",
                         "dest_root", "options", "moves", "deleted", "created_dirs", "removed_dirs",
                         "removed_junk", "skipped", "errors", "undone"}
    assert data["version"] == 1 and data["run_id"] == "20240102_030405"
    assert data["started_at"] == "2024-01-02T03:04:05" and data["status"] == "running"
    assert data["undone"] is False and data["finished_at"] is None


def test_nome_log_unico_con_suffisso(tmp_path):
    first = journal.new_log_path(tmp_path, STARTED)
    assert first == tmp_path / ".fileorganizer" / "log_20240102_030405.json"
    journal.write_log(first, {"moves": []})
    assert journal.new_log_path(tmp_path, STARTED).name == "log_20240102_030405_2.json"


def test_scrittura_atomica_e_lettura(tmp_path):
    path = tmp_path / ".fileorganizer" / "log_x.json"
    journal.write_log(path, {"nome": "città"})
    assert journal.read_log(path) == {"nome": "città"}
    assert not list(path.parent.glob("*.tmp"))
    assert "città" in path.read_text(encoding="utf-8")        # niente escape ASCII


def test_last_log_sceglie_il_piu_recente_annullabile(tmp_path):
    old = journal.new_log_path(tmp_path, datetime(2024, 1, 1, 0, 0, 0))
    new = journal.new_log_path(tmp_path, datetime(2024, 1, 2, 0, 0, 0))
    journal.write_log(old, {"moves": [{"original": "a", "new": "b"}], "undone": False})
    journal.write_log(new, {"moves": [{"original": "c", "new": "d"}], "undone": False})
    assert journal.last_log(tmp_path) == new
    journal.write_log(new, {"moves": [{"original": "c", "new": "d"}], "undone": True})
    assert journal.last_log(tmp_path) == old


def test_last_log_ignora_log_vuoti_e_corrotti(tmp_path):
    good = journal.new_log_path(tmp_path, datetime(2024, 1, 1, 0, 0, 0))
    journal.write_log(good, {"moves": [{"original": "a", "new": "b"}]})
    journal.write_log(journal.new_log_path(tmp_path, datetime(2024, 1, 2, 0, 0, 0)), {"moves": []})
    bad = journal.new_log_path(tmp_path, datetime(2024, 1, 3, 0, 0, 0))
    bad.write_text("{non json", encoding="utf-8")
    assert journal.last_log(tmp_path) == good
    assert journal.last_log(tmp_path / "inesistente") is None
    assert json.loads(good.read_text())["moves"]
