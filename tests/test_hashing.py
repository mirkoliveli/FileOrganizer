"""Test di `sha256_file` (interruzione a blocchi, byte letti) e di `HashCache`."""
import hashlib
import threading

import pytest

from fileorganizer.hashing import HashCache, hash_shared_sizes, sha256_file
from fileorganizer.models import PlanCancelled
from fileorganizer.planner import build_plan
from .conftest import fake_resolver, make_tree


def test_on_bytes_somma_alla_dimensione_del_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"x" * 21)
    seen = []
    digest = sha256_file(path, chunk=4, on_bytes=seen.append)
    assert sum(seen) == 21 and len(seen) == 6
    assert digest == hashlib.sha256(b"x" * 21).hexdigest()


def test_interruzione_a_meta_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"x" * 40)
    cancel, seen = threading.Event(), []
    def on_bytes(count):
        seen.append(count)
        cancel.set()                      # interrompe dopo il primo blocco
    with pytest.raises(PlanCancelled):
        sha256_file(path, chunk=4, on_bytes=on_bytes, cancel_event=cancel)
    assert sum(seen) == 4                  # molto prima della fine del file


class Recorder:
    """Store finto: registra le scritture."""
    notes = []
    def __init__(self):
        self.puts = []
    def get(self, *args):
        return None
    def put(self, *args):
        self.puts.append(args)
    def flush(self):
        pass


def test_hashcache_non_memorizza_il_file_interrotto(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"x" * 40)
    cancel, store = threading.Event(), Recorder()
    cache = HashCache(store=store, chunk=4)
    cache.configure(on_bytes=lambda n: cancel.set(), cancel_event=cancel)
    with pytest.raises(PlanCancelled):
        cache(path)
    assert store.puts == [] and cache.calls == 0 and cache.peek(path) is None


def test_build_plan_interrotto_a_meta_file_non_lascia_un_piano(tree):
    make_tree(tree, {"a/x.jpg": "A" * 40, "b/y.jpg": "A" * 40})
    cancel, blocks = threading.Event(), []
    class Spy(HashCache):
        def configure(self, on_bytes=None, cancel_event=None):
            def spy(count):
                blocks.append(count)
                cancel.set()
            super().configure(on_bytes=spy if on_bytes else None, cancel_event=cancel_event)
    with pytest.raises(PlanCancelled):
        build_plan(tree, resolver=fake_resolver({}), hasher=Spy(chunk=4), cancel_event=cancel)
    assert sum(blocks) == 4                # si è fermato nel primo file, dopo un blocco


def test_hash_shared_sizes_regola_ordine_e_non_leggibili(tmp_path):
    for name, content in {"b": "11", "a": "22", "c": "3", "d": "444"}.items():
        (tmp_path / name).write_text(content)
    read = []
    def hasher(path):
        read.append(path.name)
        if path.name == "b":
            raise OSError("illeggibile")
        return "h_" + path.name
    items = [(tmp_path / n, (tmp_path / n).stat().st_size) for n in "bacd"]
    digests, unreadable = hash_shared_sizes(items, hasher)
    assert read == ["a", "b"]                         # solo dimensione condivisa, in ordine di percorso
    assert digests == {tmp_path / "a": "h_a"} and unreadable == [tmp_path / "b"]


def test_hash_shared_sizes_gli_hash_noti_non_pesano_sui_byte_totali(tmp_path):
    for name in "ab":
        (tmp_path / name).write_text("xxxx")
    (tmp_path / "c").write_text("yyyy")
    items = [(tmp_path / n, 4) for n in "abc"]
    class Known:
        def peek(self, path):
            return "noto" if path.name == "a" else None
        def __call__(self, path):
            return "calcolato"
    events = []
    from fileorganizer.progress import PhaseTracker
    digests, _ = hash_shared_sizes(items, Known(), PhaseTracker(events.append, 1))
    assert digests[tmp_path / "a"] == "noto" and digests[tmp_path / "b"] == "calcolato"
    assert events[0].done == 1 and events[0].total == 3 and events[0].bytes_total == 8
    assert events[-1].done == 3 and events[-1].bytes_done == 8
