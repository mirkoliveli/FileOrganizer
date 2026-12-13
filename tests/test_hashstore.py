"""Test della cache degli hash su disco (SQLite): hit/miss, invalidazione, robustezza."""
import os
import sqlite3
import threading
from datetime import datetime

import pytest

from fileorganizer import journal, scanner
from fileorganizer.dedupe import build_dedupe_plan
from fileorganizer.executor import execute
from fileorganizer.hashing import HashCache, sha256_file
from fileorganizer.hashstore import CACHE_FILE_NAME, HashStore
from fileorganizer.models import DupAction, PlanCancelled
from fileorganizer.planner import build_plan
from fileorganizer.undo import undo
from .conftest import fake_resolver, make_tree

D = datetime
DAY = D(2023, 4, 15, 10, 0, 0)


def db_file(root):
    return root / ".fileorganizer" / CACHE_FILE_NAME


def rows(root):
    """Righe della cache lette con una connessione indipendente."""
    conn = sqlite3.connect(str(db_file(root)))
    try:
        return conn.execute("SELECT path, size, mtime_ns, sha256 FROM hashes").fetchall()
    finally:
        conn.close()


def cached(root, **kw):
    return HashCache(store=HashStore([root], **kw))


def test_hit_miss_e_persistenza_tra_esecuzioni(tree):
    make_tree(tree, {"a.jpg": "AAAA", "b.jpg": "BBBB"})
    first = cached(tree)
    assert first(tree / "a.jpg") == sha256_file(tree / "a.jpg") and first.calls == 1
    first(tree / "a.jpg")
    assert first.calls == 1                       # memoria
    first.close()
    second = cached(tree)
    assert second(tree / "a.jpg") == sha256_file(tree / "a.jpg")
    assert second.calls == 0                      # hit su disco
    second(tree / "b.jpg")
    assert second.calls == 1                      # miss


def test_invalidazione_se_cambiano_dimensione_o_mtime(tree):
    make_tree(tree, {"a.jpg": "AAAA"})
    path = tree / "a.jpg"
    first = cached(tree)
    first(path)
    first.close()
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))   # mtime cambiato
    second = cached(tree)
    second(path)
    assert second.calls == 1
    second.close()
    path.write_text("AAAAAA")                                              # dimensione cambiata
    third = cached(tree)
    assert third(path) == sha256_file(path) and third.calls == 1
    third.close()
    assert len(rows(tree)) == 1                                            # niente righe vecchie


def test_chiave_relativa_sopravvive_allo_spostamento_della_cartella(tmp_path):
    root = tmp_path / "disco1"
    make_tree(root, {"x/a.jpg": "AAAA"})
    first = cached(root)
    first(root / "x/a.jpg")
    first.close()
    moved = tmp_path / "altro_punto_di_mount"
    os.rename(root, moved)
    second = cached(moved)
    second(moved / "x/a.jpg")
    assert second.calls == 0


def test_origine_e_destinazione_scrivono_nella_propria_radice(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    make_tree(src, {"in/n.jpg": "SAME"})
    make_tree(dst, {"2023_04/v.jpg": "SAME"})
    hasher = HashCache(store=HashStore([src, dst]))
    plan = build_plan(src, dst, resolver=fake_resolver({"n.jpg": DAY}), hasher=hasher)
    hasher.close()
    assert plan.entries[0].is_duplicate
    assert [r[0] for r in rows(src)] == ["in/n.jpg"]
    assert [r[0] for r in rows(dst)] == ["2023_04/v.jpg"]


def test_database_corrotto_si_ignora_e_si_calcola(tree):
    make_tree(tree, {"a.jpg": "AAAA", "b.jpg": "AAAA"})
    db_file(tree).parent.mkdir()
    db_file(tree).write_bytes(b"questo non e' un database sqlite" * 10)
    hasher = cached(tree)
    plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    assert plan.entries[1].is_duplicate and hasher.calls == 2
    assert any("Cache degli hash non disponibile" in n for n in plan.notes)
    assert db_file(tree).read_bytes().startswith(b"questo")        # nessuna riparazione


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora i permessi")
def test_cartella_in_sola_lettura_si_calcola_senza_cache(tree):
    make_tree(tree, {"a.jpg": "AAAA", "b.jpg": "AAAA"})
    tree.chmod(0o555)
    try:
        hasher = cached(tree)
        plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    finally:
        tree.chmod(0o755)
    assert plan.entries[1].is_duplicate and hasher.calls == 2
    assert any("Cache degli hash non disponibile" in n for n in plan.notes)
    assert not (tree / ".fileorganizer").exists()


def test_database_bloccato_da_un_altro_processo(tree):
    make_tree(tree, {"a.jpg": "AAAA", "b.jpg": "AAAA"})
    seed = cached(tree)
    seed(tree / "a.jpg")
    seed.close()
    other = sqlite3.connect(str(db_file(tree)), isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    try:
        hasher = cached(tree, timeout=0.05)
        plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    finally:
        other.close()
    assert plan.entries[1].is_duplicate
    assert any("Cache degli hash non disponibile" in n for n in plan.notes)


def test_scrittura_a_lotti_in_una_transazione(tree):
    make_tree(tree, {n: n for n in ("a", "b", "c")})
    store = HashStore([tree], batch_size=2)
    def put(name):
        stat = (tree / name).stat()
        store.put(tree / name, stat.st_size, stat.st_mtime_ns, "h" + name)
    put("a")
    assert not db_file(tree).exists()             # niente scrittura per singolo file
    put("b")
    assert len(rows(tree)) == 2                   # lotto pieno
    put("c")
    assert len(rows(tree)) == 2
    store.flush()
    assert len(rows(tree)) == 3
    store.close()


def test_flush_quando_l_anteprima_e_interrotta(tree):
    make_tree(tree, {f"{d}/f.jpg": "X" * (10 + i) for i, d in enumerate("abcd")}
              | {f"{d}/g.jpg": "X" * (10 + i) for i, d in enumerate("abcd")})
    cancel = threading.Event()
    def stop_at_third(event):
        if event.phase == "Hash" and event.done >= 3:
            cancel.set()
    hasher = cached(tree, batch_size=1000)
    with pytest.raises(PlanCancelled):
        build_plan(tree, resolver=fake_resolver({}), hasher=hasher, progress_cb=stop_at_third,
                   cancel_event=cancel)
    assert len(rows(tree)) == 3                   # i file completati sono stati salvati


def test_flush_quando_il_solo_duplicati_e_interrotto(tree):
    make_tree(tree, {f"{d}/f.jpg": "X" * (10 + i) for i, d in enumerate("abcd")}
              | {f"{d}/g.jpg": "X" * (10 + i) for i, d in enumerate("abcd")})
    cancel = threading.Event()

    def stop_at_third(event):
        if event.phase == "Hash" and event.done >= 3:
            cancel.set()

    hasher = cached(tree, batch_size=1000)
    with pytest.raises(PlanCancelled):
        build_dedupe_plan(tree, resolver=fake_resolver({}), hasher=hasher,
                          progress_cb=stop_at_third, cancel_event=cancel)
    assert len(rows(tree)) == 3                   # i file completati sono stati salvati


def test_hasher_creato_nel_thread_principale_e_usato_in_un_worker(tree):
    make_tree(tree, {"a.jpg": "AAAA"})
    hasher = cached(tree)
    errors = []
    def worker():
        try:
            hasher(tree / "a.jpg")
            hasher.close()
        except Exception as exc:  # pragma: no cover
            errors.append(exc)
    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert errors == [] and len(rows(tree)) == 1


def test_hasher_creato_e_usato_dentro_un_worker(tree):
    make_tree(tree, {"a.jpg": "AAAA"})
    errors = []

    def worker():
        try:
            hasher = cached(tree)
            hasher(tree / "a.jpg")
            hasher.close()
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert errors == [] and len(rows(tree)) == 1


def test_il_file_della_cache_non_disturba_scanner_log_ed_annullamento(tree):
    make_tree(tree, {"x/a.jpg": "SAME", "y/b.jpg": "SAME", "z/c.jpg": "ALTRO!"})
    hasher = cached(tree)
    plan = build_plan(tree, resolver=fake_resolver({"a.jpg": DAY, "b.jpg": DAY, "c.jpg": DAY}),
                      hasher=hasher)
    hasher.close()
    assert db_file(tree).exists()
    assert not any(CACHE_FILE_NAME in str(p) for p in scanner.scan(tree, tree, include_managed=True).media)
    result = execute(plan)
    assert db_file(tree).exists()                  # la pulizia delle cartelle vuote la rispetta
    assert journal.list_logs(tree) == [result.log_path]
    assert undo(result.log_path).ok
    assert db_file(tree).exists()


def test_cache_falsificata_non_puo_causare_un_eliminazione(tree):
    """La cache non è mai usata dalla verifica prima dell'eliminazione: resta il confronto byte per byte."""
    make_tree(tree, {"a/o.jpg": "AAAA", "b/d.jpg": "BBBB"})      # stessa dimensione, contenuto diverso
    seed = cached(tree)
    seed(tree / "a/o.jpg")
    stat = (tree / "b/d.jpg").stat()
    seed._store.put(tree / "b/d.jpg", stat.st_size, stat.st_mtime_ns,
                    sha256_file(tree / "a/o.jpg"))                 # riga falsa: d.jpg "uguale" a o.jpg
    seed.close()
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": D(2020, 1, 1)}),
                             hasher=cached(tree))
    assert [e.source.name for e in plan.entries] == ["d.jpg"]      # l'anteprima si fida della cache...
    result = execute(plan)
    assert (tree / "b/d.jpg").read_text() == "BBBB" and result.deleted == 0     # ...l'esecuzione no
    assert "non coincide" in result.errors[0]["message"]
