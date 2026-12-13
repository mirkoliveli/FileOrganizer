"""Sequenza degli eventi di avanzamento: nomi e numerazione delle fasi, hash a byte."""
import threading
from datetime import datetime

import pytest

from fileorganizer.dedupe import build_dedupe_plan
from fileorganizer.executor import execute
from fileorganizer.hashing import HashCache
from fileorganizer.models import DupAction, PlanCancelled
from fileorganizer.planner import build_plan
from fileorganizer.undo import undo
from .conftest import fake_resolver, make_tree

D = datetime
DAY = D(2023, 4, 15, 10, 0, 0)


def phases(events):
    """Fasi nell'ordine della prima comparsa: [(nome, indice, totale fasi)]."""
    seen = []
    for e in events:
        item = (e.phase, e.phase_index, e.phase_count)
        if item not in seen:
            seen.append(item)
    return seen


def test_fasi_di_riordina_anteprima(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME", "c/u.jpg": "UNICO"})
    events = []
    build_plan(tree, resolver=fake_resolver({}), progress_cb=events.append)
    assert phases(events) == [("Scansione", 1, 4), ("Date", 2, 4), ("Hash", 3, 4),
                              ("Confronto", 4, 4)]
    assert events[-1].phase == "Confronto" and events[-1].done == events[-1].total == 3
    dates = [e for e in events if e.phase == "Date"]
    assert dates[0].done == 0 and dates[-1].done == dates[-1].total == 3


def test_fase_hash_compare_anche_senza_nulla_da_leggere(tree):
    make_tree(tree, {"a.jpg": "A", "b.jpg": "BB"})
    events = []
    build_plan(tree, resolver=fake_resolver({}), progress_cb=events.append)
    hash_events = [e for e in events if e.phase == "Hash"]
    assert [(e.done, e.total) for e in hash_events] == [(0, 0)]
    assert [p[0] for p in phases(events)] == ["Scansione", "Date", "Hash", "Confronto"]


def test_fasi_di_solo_duplicati(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME", "c/u.jpg": "UNICO"})
    events = []
    build_dedupe_plan(tree, resolver=fake_resolver({}), progress_cb=events.append)
    assert phases(events) == [("Scansione", 1, 3), ("Hash", 2, 3), ("Confronto", 3, 3)]
    assert events[-1].done == events[-1].total == 2     # i due membri del gruppo


def test_avanzamento_hash_a_byte(tree):
    make_tree(tree, {"a/x.jpg": "A" * 100, "b/y.jpg": "B" * 100, "c/z.jpg": "C" * 50,
                     "d/w.jpg": "D" * 50, "e/u.jpg": "U" * 7})
    events = []
    build_plan(tree, resolver=fake_resolver({}), progress_cb=events.append)
    hash_events = [e for e in events if e.phase == "Hash"]
    assert {e.bytes_total for e in hash_events} == {300}
    assert {e.total for e in hash_events} == {4}
    done = [e.bytes_done for e in hash_events]
    assert done == sorted(done) and done[0] == 0 and done[-1] == 300


def test_avanzamento_hash_esclude_gli_hash_gia_in_cache(tree):
    from fileorganizer.hashstore import HashStore
    make_tree(tree, {"a/x.jpg": "A" * 100, "b/y.jpg": "A" * 100})
    warm = HashCache(store=HashStore([tree]))
    build_plan(tree, resolver=fake_resolver({}), hasher=warm)
    warm.close()
    events = []
    build_plan(tree, resolver=fake_resolver({}), hasher=HashCache(store=HashStore([tree])),
               progress_cb=events.append)
    first = [e for e in events if e.phase == "Hash"][0]
    assert first.bytes_total == 0 and first.done == first.total == 2


def test_interruzione_dalla_callback_durante_l_hash(tree):
    make_tree(tree, {f"{d}/f.jpg": "SAME" for d in "abcd"})
    cancel = threading.Event()
    def cb(event):
        if event.phase == "Hash" and event.done >= 1:
            cancel.set()
    with pytest.raises(PlanCancelled):
        build_plan(tree, resolver=fake_resolver({}), progress_cb=cb, cancel_event=cancel)


def test_fasi_di_esecuzione(tree):
    # solo spostamenti
    make_tree(tree, {"a.jpg": "1", "b.jpg": "22"})
    events = []
    execute(build_plan(tree, resolver=fake_resolver({"a.jpg": DAY, "b.jpg": DAY})),
            progress_cb=events.append)
    assert phases(events) == [("Spostamento", 1, 1)]


def test_fasi_di_esecuzione_con_eliminazione(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME", "c/m.jpg": "ALTRO"})
    plan = build_plan(tree, dup_action=DupAction.DELETE,
                      resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY, "m.jpg": DAY}))
    events = []
    execute(plan, progress_cb=events.append)
    assert phases(events) == [("Spostamento", 1, 2), ("Verifica ed eliminazione", 2, 2)]
    delete = [e for e in events if e.phase == "Verifica ed eliminazione"]
    assert [(e.done, e.total) for e in delete] == [(0, 1), (1, 1)]   # la barra riparte da zero


def test_fasi_di_esecuzione_solo_eliminazione(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": DAY}))
    events = []
    execute(plan, progress_cb=events.append)
    assert phases(events) == [("Verifica ed eliminazione", 1, 1)]


def test_dry_run_non_emette_eventi(tree):
    make_tree(tree, {"a.jpg": "1"})
    events = []
    execute(build_plan(tree, resolver=fake_resolver({"a.jpg": DAY})), dry_run=True,
            progress_cb=events.append)
    assert events == []


def test_annullamento_emette_la_fase_ripristino(tree):
    make_tree(tree, {"a.jpg": "1", "b.jpg": "22"})
    result = execute(build_plan(tree, resolver=fake_resolver({"a.jpg": DAY, "b.jpg": DAY})))
    events = []
    undo(result.log_path, progress_cb=events.append)
    assert phases(events) == [("Ripristino", 1, 1)]
    assert events[-1].done == events[-1].total == 2
