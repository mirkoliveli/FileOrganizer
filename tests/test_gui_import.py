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
    assert COLUMNS == ("Percorso originale", "Filename originale", "Percorso nuovo",
                       "Filename nuovo", "Fonte data", "Duplicato", "Stato")
    assert all(len(r.values) == len(COLUMNS) for r in rows.values())
    # percorso e filename sono colonne separate, sia per l'originale sia per il nuovo
    assert rows["o.jpg"].values[:4] == ("a", "o.jpg", "2023_04", "2023_04_15.jpg")   # relativi
    assert rows["o.jpg"].values[4] == "EXIF" and rows["o.jpg"].values[6] == "Sposta"
    assert "dup" in rows["d.jpg"].tags and "Salta" in rows["d.jpg"].values[5]
    assert rows["d.jpg"].values[:4] == ("b", "d.jpg", "-", "-")                # niente nuovo percorso
    assert rows["d.jpg"].values[5] == "Sì, di a/o.jpg (Salta)"                 # anche l'originale è relativo
    assert rows["d.jpg"].values[6] == "Salta (duplicato)"
    assert "senzadata" in rows["n.jpg"].tags and rows["n.jpg"].values[4] == "Nessuna"
    assert rows["n.xmp"].values[6] == "Sposta (sidecar)"
    assert rows["n.xmp"].values[:2] == ("c", "n.xmp")


def test_anteprima_segue_l_azione_globale_sui_duplicati(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}))
    set_global_action(plan, DupAction.MOVE)
    row = [r for r in format_rows(plan) if r.entry.source.name == "d.jpg"][0]
    assert row.values[6] == "Sposta in duplicati" and "Sposta in duplicati" in row.values[5]
    assert row.values[2:4] == ("duplicati", "d.jpg")


def test_testo_riepilogo():
    text = summary_text({"spostati": 3, "saltati": 1, "duplicati": 1, "senza_data": 2, "errori": 0})
    assert text == "Spostati: 3 | Saltati: 1 | Duplicati: 1 | Senza data: 2 | Errori: 0"


def test_icona_presente_in_tutte_le_dimensioni():
    paths = gui.icon_paths()
    assert [p.name for p in paths] == [f"icon_{s}.png" for s in gui.ICON_SIZES]
    assert all(p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for p in paths)
    assert (gui.ASSETS_DIR / "icon.svg").is_file()


def test_percorsi_relativi_radice_destinazione_separata_e_fuori_radice(tree, tmp_path):
    from fileorganizer.viewmodel import relative_path
    make_tree(tree, {"top.jpg": "1", "a/b/deep.jpg": "2"})
    out = tmp_path / "out"
    plan = build_plan(tree, out, resolver=fake_resolver({"top.jpg": DAY, "deep.jpg": DAY}))
    rows = {r.entry.source.name: r for r in format_rows(plan)}
    assert rows["top.jpg"].values[:2] == (".", "top.jpg")                 # file nella radice: "."
    assert rows["deep.jpg"].values[0] == "a/b"
    assert rows["top.jpg"].values[2] == "2023_04"                          # relativo alla destinazione
    assert relative_path(tmp_path / "altrove" / "x", tree, out) == str(tmp_path / "altrove" / "x")
    assert relative_path(out, out) == "."
