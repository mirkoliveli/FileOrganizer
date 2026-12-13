"""Test della CLI chiamando `cli.main` su alberi temporanei."""

import io

import pytest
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
    assert code == 0 and "Dry-run" in out
    assert "x | a.jpg | 2023_04 | 2023_04_15.jpg" in out                       # 4 colonne, percorsi relativi
    assert f"Origine: {tree}" in out and f"Destinazione: {tree}" in out
    assert any(l.startswith("Percorso originale | Filename originale |") for l in out.splitlines())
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


# ---- sottocomando `duplicates` --------------------------------------------------
def patch_dedupe(monkeypatch):
    """Il resolver reale usa l'mtime: qui l'originale è `a/o.jpg` (data vecchia garantita)."""
    from fileorganizer import dedupe
    original = dedupe.build_dedupe_plan

    def build(source, action, **kw):
        return original(source, action, resolver=fake_resolver({"o.jpg": datetime(2020, 1, 1)}), **kw)
    monkeypatch.setattr(cli, "build_dedupe_plan", build)


def test_organize_senza_opzione_sposta_i_duplicati_in_duplicati(tree, monkeypatch):
    make_tree(tree, {"x/a.jpg": "1", "y/b.jpg": "1"})
    patch_dates(monkeypatch, {"a.jpg": DAY["a.jpg"], "b.jpg": DAY["a.jpg"]})
    code, out, err = call(["organize", str(tree), "--yes"], monkeypatch)
    assert code == 0 and (tree / "duplicati/b.jpg").exists()


def test_duplicates_dry_run_non_tocca_nulla(tree, monkeypatch):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    patch_dedupe(monkeypatch)
    before = snapshot(tree, ignore=())
    code, out, err = call(["duplicates", str(tree), "--action", "delete", "--dry-run"], monkeypatch)
    assert code == 0 and "Dry-run" in out and "Eliminati: 1" in out
    assert snapshot(tree, ignore=()) == before


def test_duplicates_delete_richiede_la_parola_di_conferma(tree, monkeypatch):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    patch_dedupe(monkeypatch)
    code, out, err = call(["duplicates", str(tree), "--action", "delete"], monkeypatch, answer="s")
    assert code == 0 and "annullata" in out and (tree / "b/d.jpg").exists()      # "s" non basta
    code, out, err = call(["duplicates", str(tree), "--action", "delete"], monkeypatch,
                          answer="ELIMINA")
    assert code == 0 and not (tree / "b/d.jpg").exists() and (tree / "a/o.jpg").exists()
    assert "Eliminati: 1" in out and "Log:" in out


def test_duplicates_delete_con_yes_non_chiede_nulla(tree, monkeypatch):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    patch_dedupe(monkeypatch)

    def no_input(_prompt):
        raise AssertionError("non doveva chiedere conferma")
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["duplicates", str(tree), "--action", "delete", "--yes"],
                    out=out, err=err, input_fn=no_input)
    assert code == 0 and not (tree / "b/d.jpg").exists()


def test_duplicates_di_default_sposta_e_undo_ripristina(tree, monkeypatch):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    before = snapshot(tree)
    patch_dedupe(monkeypatch)
    code, out, err = call(["duplicates", str(tree)], monkeypatch)
    assert code == 0 and (tree / "duplicati/d.jpg").exists()
    code, out, err = call(["undo", "--dest", str(tree)], monkeypatch)
    assert code == 0 and snapshot(tree) == before


def test_duplicates_cartella_inesistente(tree, monkeypatch):
    code, out, err = call(["duplicates", str(tree / "nope")], monkeypatch)
    assert code == 2 and "non trovata" in err


def test_organize_con_delete_chiede_la_parola_di_conferma(tree, monkeypatch):
    make_tree(tree, {"x/a.jpg": "1", "y/b.jpg": "1"})
    patch_dates(monkeypatch, {"a.jpg": DAY["a.jpg"], "b.jpg": DAY["a.jpg"]})
    code, out, err = call(["organize", str(tree), "--duplicates", "delete"], monkeypatch, answer="s")
    assert code == 0 and "annullata" in out and (tree / "y/b.jpg").exists()      # "s" non basta
    code, out, err = call(["organize", str(tree), "--duplicates", "delete"], monkeypatch,
                          answer="ELIMINA")
    assert code == 0 and "Eliminati: 1" in out
    assert not (tree / "y/b.jpg").exists() and (tree / "2023_04/2023_04_15.jpg").exists()
class TtyStringIO(io.StringIO):
    """StringIO che finge di essere un terminale."""
    def isatty(self):
        return True


def run_cli(argv, err):
    out = io.StringIO()
    code = cli.main(argv, out=out, err=err, input_fn=lambda prompt: "s")
    return code, out.getvalue()


def test_avanzamento_su_stderr_solo_se_terminale(tree, monkeypatch):
    make_tree(tree, {"a/x.jpg": "SAME", "b/y.jpg": "SAME"})
    patch_dates(monkeypatch, DAY)
    tty, plain = TtyStringIO(), io.StringIO()
    code_tty, out_tty = run_cli(["organize", str(tree), "--dry-run"], tty)
    code_plain, out_plain = run_cli(["organize", str(tree), "--dry-run"], plain)
    assert plain.getvalue() == ""                                  # silenzio con stderr non tty
    assert "Scansione 1/4" in tty.getvalue() and "Hash 3/4" in tty.getvalue()
    assert "Confronto 4/4" in tty.getvalue()
    assert (code_tty, out_tty) == (code_plain, out_plain)          # stdout e codice identici


def test_avanzamento_su_terminale_per_duplicati_ed_esecuzione(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME"})
    tty = TtyStringIO()
    code, out = run_cli(["duplicates", str(tree), "--yes"], tty)
    assert code == 0
    assert "Scansione 1/3" in tty.getvalue() and "Spostamento 1/1" in tty.getvalue()


def test_tty_progress_limita_la_frequenza():
    from fileorganizer.progress import ProgressEvent
    clock = [0.0]
    err = TtyStringIO()
    progress = cli.TtyProgress(err, interval=0.5, clock=lambda: clock[0])
    for i in range(1, 100):                       # 99 eventi nello stesso istante
        progress(ProgressEvent("Date", 2, 4, i, 1000))
    assert err.getvalue().count("\r") == 1
    clock[0] = 1.0
    progress(ProgressEvent("Date", 2, 4, 500, 1000))
    progress(ProgressEvent("Hash", 3, 4, 0, 10))   # cambio fase: sempre mostrato, riga nuova
    progress.close()
    assert err.getvalue().count("\r") == 3 and err.getvalue().count("\n") == 2


@pytest.mark.real_cache
def test_cache_vera_creata_e_riusata_dalla_seconda_esecuzione(tree, monkeypatch):
    from fileorganizer import hashing
    make_tree(tree, {"a/x.jpg": "SAME", "b/y.jpg": "SAME"})
    patch_dates(monkeypatch, DAY)
    created = []
    real = hashing.default_hasher
    def spy(roots):
        created.append(real(roots))
        return created[-1]
    monkeypatch.setattr(hashing, "default_hasher", spy)
    code, _out, _err = call(["organize", str(tree), "--dry-run"], monkeypatch)
    assert code == 0 and (tree / ".fileorganizer/hash_cache.sqlite3").exists()
    call(["organize", str(tree), "--dry-run"], monkeypatch)
    assert [h.calls for h in created] == [2, 0]
