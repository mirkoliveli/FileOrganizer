"""Test dell'esecuzione: spostamenti, log, pulizia cartelle, conflitti, cancel, dry-run."""

import threading
from datetime import datetime

from fileorganizer import journal
from fileorganizer.executor import execute
from fileorganizer.models import DupAction
from fileorganizer.planner import build_plan

from .conftest import fake_resolver, make_tree, snapshot

D = datetime
DAY = D(2023, 4, 15, 10, 20, 30)
FIXED_NOW = lambda: D(2024, 1, 2, 3, 4, 5)


def run(tree, files, dates, **kwargs):
    """Crea i file, costruisce il piano ed esegue; restituisce (piano, esito)."""
    make_tree(tree, files)
    plan = build_plan(tree, resolver=fake_resolver(dates))
    return plan, execute(plan, now=FIXED_NOW, **kwargs)


def test_file_spostati_e_log_completo(tree):
    plan, result = run(tree, {"a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x", "b/senza.jpg": "2"},
                       {"IMG_1.jpg": DAY})
    assert (tree / "2023_04/2023_04_15.jpg").read_text() == "1"
    assert (tree / "2023_04/2023_04_15.xmp").read_text() == "x"
    assert (tree / "senza_data/senza.jpg").read_text() == "2"
    assert result.moved == 3 and not result.errors and not result.cancelled
    log = journal.read_log(result.log_path)
    assert result.log_path.name == "log_20240102_030405.json"
    assert log["version"] == 1 and log["status"] == "completed" and log["undone"] is False
    assert log["source_root"] == str(tree) and log["dest_root"] == str(tree)
    assert log["finished_at"] == "2024-01-02T03:04:05"
    by_orig = {m["original"]: m for m in log["moves"]}
    main = by_orig[str(tree / "a/IMG_1.jpg")]
    assert main["new"] == str(tree / "2023_04/2023_04_15.jpg")
    assert main["date_source"] == "exif" and main["role"] == "main" and len(main["hash"]) == 64
    assert by_orig[str(tree / "a/IMG_1.xmp")]["role"] == "sidecar"
    assert by_orig[str(tree / "b/senza.jpg")]["date_source"] == "none"
    assert log["created_dirs"] == [str(tree / "2023_04"), str(tree / "senza_data")]
    assert set(log["removed_dirs"]) == {str(tree / "a"), str(tree / "b")}


def test_cartelle_vuote_rimosse_anche_con_soli_file_spazzatura_e_annidate(tree):
    plan, result = run(tree, {"a/b/c/f.jpg": "1", "a/Thumbs.db": "j", "a/b/.DS_Store": "j",
                              "a/b/._f.jpg": "j", "tieni/altro.txt": "t", "gia_vuota/": "",
                              "misto/m.jpg": "2", "misto/note.txt": "n"},
                       {"f.jpg": DAY, "m.jpg": DAY})
    assert not (tree / "a").exists() and not (tree / "gia_vuota").exists()
    assert (tree / "tieni/altro.txt").exists()
    assert (tree / "misto/note.txt").exists()                 # cartella con file reale: resta
    log = journal.read_log(result.log_path)
    assert log["removed_dirs"].index(str(tree / "a/b/c")) < log["removed_dirs"].index(str(tree / "a"))
    assert sorted(log["removed_junk"]) == sorted(str(tree / p) for p in ("a/Thumbs.db", "a/b/.DS_Store", "a/b/._f.jpg"))


def test_radici_e_cartelle_gestite_non_vengono_mai_rimosse(tree):
    make_tree(tree, {"2023_01/": "", "senza_data/": "", "duplicati/": "", "a/f.jpg": "1"})
    plan = build_plan(tree, resolver=fake_resolver({"f.jpg": DAY}))
    execute(plan)
    for name in ("2023_01", "senza_data", "duplicati", ".fileorganizer"):
        assert (tree / name).is_dir(), name
    assert tree.is_dir() and not (tree / "a").exists()


def test_radice_di_origine_resta_anche_se_svuotata_con_destinazione_separata(tree, tmp_path):
    make_tree(tree, {"a/f.jpg": "1"})
    out = tmp_path / "out"
    plan = build_plan(tree, out, resolver=fake_resolver({"f.jpg": DAY}))
    result = execute(plan)
    assert tree.is_dir() and not (tree / "a").exists()
    assert (out / "2023_04/2023_04_15.jpg").exists()
    assert result.log_path.parent == out / ".fileorganizer"


def test_mai_sovrascrivere_target_comparso_dopo_il_piano(tree):
    make_tree(tree, {"a/f.jpg": "nuovo", "a/f.xmp": "x"})
    plan = build_plan(tree, resolver=fake_resolver({"f.jpg": DAY}))
    make_tree(tree, {"2023_04/2023_04_15.jpg": "ESISTENTE"})        # appare dopo il piano
    result = execute(plan)
    assert (tree / "2023_04/2023_04_15.jpg").read_text() == "ESISTENTE"
    assert (tree / "a/f.jpg").read_text() == "nuovo" and (tree / "a/f.xmp").exists()  # gruppo intatto
    assert result.moved == 0 and len(result.errors) == 1
    assert "esistente" in result.errors[0]["message"]


def test_progress_callback_chiamata_per_ogni_gruppo(tree):
    calls = []
    run(tree, {"a.jpg": "1", "b.jpg": "2", "b.xmp": "x"}, {"a.jpg": DAY, "b.jpg": D(2023, 5, 1, 0, 0, 1)},
        progress_cb=calls.append)
    assert [(e.phase, e.phase_index, e.phase_count) for e in calls] == [("Spostamento", 1, 1)] * 3
    assert [(e.done, e.total) for e in calls] == [(0, 3), (1, 3), (3, 3)]  # il primo è l'inizio fase


def test_cancel_ferma_tra_i_gruppi_senza_dividerli_e_registra_nel_log(tree):
    make_tree(tree, {"a.jpg": "1", "a.xmp": "x", "b.jpg": "2", "c.jpg": "3", "vuota/": ""})
    dates = {"a.jpg": D(2023, 1, 1, 0, 0, 0), "b.jpg": D(2023, 2, 1, 0, 0, 0), "c.jpg": D(2023, 3, 1, 0, 0, 0)}
    plan = build_plan(tree, resolver=fake_resolver(dates))
    cancel = threading.Event()
    result = execute(plan, cancel_event=cancel, now=FIXED_NOW,
                     progress_cb=lambda e: cancel.set() if e.done >= 2 else None)
    assert result.cancelled is True
    assert (tree / "2023_01/2023_01_01.jpg").exists() and (tree / "2023_01/2023_01_01.xmp").exists()
    assert (tree / "b.jpg").exists() and (tree / "c.jpg").exists()   # rimasti
    log = journal.read_log(result.log_path)
    assert log["status"] == "cancelled" and log["finished_at"]
    assert [m["original"] for m in log["moves"]] == [str(tree / "a.jpg"), str(tree / "a.xmp")]
    assert result.moved == 2


def test_cancel_prima_di_iniziare_non_sposta_ne_scrive_move(tree):
    make_tree(tree, {"a.jpg": "1"})
    plan = build_plan(tree, resolver=fake_resolver({"a.jpg": DAY}))
    cancel = threading.Event()
    cancel.set()
    result = execute(plan, cancel_event=cancel)
    assert result.cancelled and result.moved == 0 and (tree / "a.jpg").exists()
    assert journal.last_log(tree) is None            # log senza nulla da annullare


def test_dry_run_non_tocca_nulla_nemmeno_log_o_cartelle(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x", "vuota/": "", "a/Thumbs.db": "j"})
    plan = build_plan(tree, resolver=fake_resolver({"IMG_1.jpg": DAY}))
    before = snapshot(tree, ignore=())
    result = execute(plan, dry_run=True)
    assert snapshot(tree, ignore=()) == before
    assert not (tree / ".fileorganizer").exists()
    assert result.dry_run and result.moved == 2 and result.log_path is None


def test_duplicati_saltati_compaiono_nel_log_e_nel_riepilogo(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}),
                      dup_action=DupAction.SKIP)
    result = execute(plan)
    assert (tree / "b/d.jpg").exists()
    log = journal.read_log(result.log_path)
    assert log["skipped"] == [{"path": str(tree / "b/d.jpg"), "reason": "duplicate",
                               "duplicate_of": str(tree / "a/o.jpg")}]
    assert result.summary["duplicati"] == 1 and result.summary["spostati"] == 1


def test_log_periodico_durante_l_esecuzione(tree):
    make_tree(tree, {f"f{i}.jpg": str(i) for i in range(3)})
    dates = {f"f{i}.jpg": D(2023, 1, 1 + i, 0, 0, 0) for i in range(3)}
    plan = build_plan(tree, resolver=fake_resolver(dates))
    seen = []

    def watch(event):
        if event.done == 0:  # evento di inizio fase
            return
        log = journal.read_log(next(journal.log_dir(tree).glob("log_*.json")))
        seen.append((log["status"], len(log["moves"])))
    execute(plan, progress_cb=watch, log_every=1)
    assert seen == [("running", 1), ("running", 2), ("running", 3)]
