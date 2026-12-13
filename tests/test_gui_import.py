"""Test della GUI senza display: import non fatale, messaggio chiaro, viewmodel dell'anteprima."""

from datetime import datetime
from types import SimpleNamespace

from fileorganizer import gui
from fileorganizer.models import DupAction
from fileorganizer.planner import build_plan, set_global_action
from fileorganizer.viewmodel import COLUMNS, format_rows, summary_text

from .conftest import fake_resolver, make_tree

DAY = datetime(2023, 4, 15, 10, 0, 0)


def test_modulo_importabile_e_main_senza_tkinter_non_solleva(monkeypatch, capsys):
    monkeypatch.setattr(gui, "TK_AVAILABLE", False)
    assert gui.main() == 1
    captured = capsys.readouterr()
    assert "python3-tk" in captured.err and "Traceback" not in captured.err


def test_main_senza_display_gestisce_tclerror(monkeypatch, capsys):
    class FakeTclError(Exception):
        pass

    def no_display():
        raise FakeTclError("no display name")
    monkeypatch.setattr(gui, "TK_AVAILABLE", True)
    monkeypatch.setattr(gui, "tk", SimpleNamespace(Tk=no_display, TclError=FakeTclError))
    assert gui.main() == 1
    assert "python3-tk" in capsys.readouterr().err


def test_anteprima_righe_colonne_tag_e_stati(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "c/n.jpg": "N", "c/n.xmp": "x"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}),
                      dup_action=DupAction.SKIP)
    rows = {r.entry.source.name: r for r in format_rows(plan)}
    assert len(COLUMNS) == 5 and all(len(r.values) == 5 for r in rows.values())
    assert rows["o.jpg"].values[1] == str(tree / "2023_04/2023_04_15.jpg")
    assert rows["o.jpg"].values[2] == "EXIF" and rows["o.jpg"].values[4] == "Sposta"
    assert "dup" in rows["d.jpg"].tags and "Salta" in rows["d.jpg"].values[3]
    assert rows["d.jpg"].values[1] == "-" and rows["d.jpg"].values[4] == "Salta (duplicato)"
    assert "senzadata" in rows["n.jpg"].tags and rows["n.jpg"].values[2] == "Nessuna"
    assert rows["n.xmp"].values[4] == "Sposta (sidecar)"


def test_anteprima_segue_l_azione_globale_sui_duplicati(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}))
    set_global_action(plan, DupAction.MOVE)
    row = [r for r in format_rows(plan) if r.entry.source.name == "d.jpg"][0]
    assert row.values[4] == "Sposta in duplicati" and "Sposta in duplicati" in row.values[3]


def test_testo_riepilogo():
    text = summary_text({"spostati": 3, "saltati": 1, "duplicati": 1, "senza_data": 2, "errori": 0})
    assert text == "Spostati: 3 | Saltati: 1 | Duplicati: 1 | Senza data: 2 | Errori: 0"


def test_icona_presente_in_tutte_le_dimensioni():
    paths = gui.icon_paths()
    assert [p.name for p in paths] == [f"icon_{s}.png" for s in gui.ICON_SIZES]
    assert all(p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for p in paths)
    assert (gui.ASSETS_DIR / "icon.svg").is_file()
