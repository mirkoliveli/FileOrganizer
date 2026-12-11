"""Test della CLI chiamando `cli.main` su alberi temporanei."""

import io
from datetime import datetime

from fileorganizer import cli
from fileorganizer.dates import DateResolver

from .conftest import fake_resolver, make_tree, snapshot


def call(argv, monkeypatch, answer="s"):
    """Esegue la CLI con stdout/stderr catturati; restituisce (codice, out, err)."""
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, out=out, err=err, input_fn=lambda prompt: answer)
    return code, out.getvalue(), err.getvalue()


def patch_dates(monkeypatch, mapping):
    """Sostituisce il resolver di default con uno basato su una mappa di date."""
    from fileorganizer import planner
    original = planner.build_plan

    def build(source, dest=None, **kw):
        return original(source, dest, resolver=fake_resolver(mapping), **kw)
    monkeypatch.setattr(cli, "build_plan", build)


DAY = {"a.jpg": datetime(2023, 4, 15, 10, 0, 0)}


def test_dry_run_stampa_anteprima_e_non_sposta_nulla(tree, monkeypatch):
    make_tree(tree, {"x/a.jpg": "1", "vuota/": ""})
    patch_dates(monkeypatch, DAY)
    before = snapshot(tree, ignore=())
    code, out, err = call(["organize", str(tree), "--dry-run"], monkeypatch)
    assert code == 0 and "2023_04/2023_04_15.jpg" in out and "Dry-run" in out
    assert snapshot(tree, ignore=()) == before and not (tree / ".fileorganizer").exists()


def test_organize_yes_sposta_e_scrive_il_log_poi_undo_ripristina(tree, monkeypatch):
    make_tree(tree, {"x/a.jpg": "1"})
    before = snapshot(tree)
    patch_dates(monkeypatch, DAY)
    code, out, err = call(["organize", str(tree), "--yes"], monkeypatch)
    assert code == 0 and (tree / "2023_04/2023_04_15.jpg").exists()
    assert "Spostati: 1" in out and "Log:" in out
    code, out, err = call(["undo", "--dest", str(tree)], monkeypatch)
    assert code == 0 and "Ripristinati: 1" in out
    assert snapshot(tree) == before


def test_conferma_negata_non_sposta(tree, monkeypatch):
    make_tree(tree, {"a.jpg": "1"})
    patch_dates(monkeypatch, DAY)
    code, out, err = call(["organize", str(tree)], monkeypatch, answer="n")
    assert code == 0 and (tree / "a.jpg").exists() and "annullata" in out


def test_opzione_duplicati_e_destinazione(tree, tmp_path, monkeypatch):
    make_tree(tree, {"a.jpg": "S", "b.jpg": "S"})
    patch_dates(monkeypatch, {"a.jpg": DAY["a.jpg"], "b.jpg": DAY["a.jpg"]})
    out_dir = tmp_path / "out"
    code, out, err = call(["organize", str(tree), "--dest", str(out_dir), "--duplicates", "move", "--yes"], monkeypatch)
    assert code == 0 and (out_dir / "duplicati/b.jpg").exists() and (out_dir / "2023_04/2023_04_15.jpg").exists()


def test_errori_di_uso_danno_codice_2(tree, tmp_path, monkeypatch):
    assert call(["organize", str(tmp_path / "manca")], monkeypatch)[0] == 2
    assert call(["organize"], monkeypatch)[0] == 2
    assert call(["undo"], monkeypatch)[0] == 2
    code, out, err = call(["undo", "--dest", str(tree)], monkeypatch)
    assert code == 2 and "Nessuna operazione" in err
    assert call(["undo", "--log", str(tree / "no.json")], monkeypatch)[0] == 2


def test_secondo_undo_dello_stesso_log_e_rifiutato(tree, monkeypatch):
    make_tree(tree, {"a.jpg": "1"})
    patch_dates(monkeypatch, DAY)
    call(["organize", str(tree), "--yes"], monkeypatch)
    log = next((tree / ".fileorganizer").glob("log_*.json"))
    assert call(["undo", "--log", str(log)], monkeypatch)[0] == 0
    assert call(["undo", "--log", str(log)], monkeypatch)[0] == 2


def test_nessun_file_da_spostare(tree, monkeypatch):
    code, out, err = call(["organize", str(tree), "--yes"], monkeypatch)
    assert code == 0 and "Niente da spostare" in out
