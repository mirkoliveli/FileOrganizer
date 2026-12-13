"""Test dell'hash "solo dove serve": un file è letto solo se condivide la dimensione con un altro."""
from datetime import datetime
from pathlib import Path

from fileorganizer import journal
from fileorganizer.dedupe import build_dedupe_plan
from fileorganizer.executor import execute
from fileorganizer.hashing import HashCache, sha256_file
from fileorganizer.hashstore import HashStore
from fileorganizer.models import DupAction
from fileorganizer.planner import build_plan
from .conftest import fake_resolver, make_tree

D = datetime
DAY = D(2023, 4, 15, 10, 0, 0)
OLD = D(2020, 1, 1, 9, 0, 0)


class Counting:
    """Hasher che registra i file letti."""
    def __init__(self):
        self.paths = []

    def __call__(self, path):
        self.paths.append(Path(path))
        return sha256_file(path)

    def names(self):
        return sorted(p.name for p in self.paths)


def by_name(plan):
    return {e.source.name: e for e in plan.entries}


def test_riordina_non_legge_i_file_con_dimensione_unica(tree):
    make_tree(tree, {"a/uno.jpg": "A", "b/due.jpg": "BB", "c/tre.jpg": "CCC"})
    hasher = Counting()
    plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    assert hasher.paths == [] and all(e.hash is None for e in plan.entries)
    result = execute(plan)
    log = journal.read_log(result.log_path)
    assert [m["hash"] for m in log["moves"]] == [None, None, None]


def test_riordina_hash_solo_per_i_duplicati_e_log_con_hash(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME", "c/u.jpg": "UNICO!"})
    hasher = Counting()
    plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    assert hasher.names() == ["d.jpg", "o.jpg"]
    entries = by_name(plan)
    assert entries["u.jpg"].hash is None and entries["d.jpg"].hash == sha256_file(tree / "b/d.jpg")
    assert entries["d.jpg"].is_duplicate and entries["d.jpg"].duplicate_of == tree / "a/o.jpg"
    assert not entries["o.jpg"].is_duplicate and not entries["u.jpg"].is_duplicate
    log = journal.read_log(execute(plan).log_path)
    hashes = {Path(m["original"]).name: m["hash"] for m in log["moves"]}
    assert hashes["u.jpg"] is None and hashes["d.jpg"] is not None


def test_riordina_il_mov_live_photo_partecipa_ma_non_e_mai_duplicato(tree):
    make_tree(tree, {"a/IMG_1.jpg": "FOTO-LIVE", "a/IMG_1.mov": "VIDEO", "b/clip.mov": "VIDEO"})
    hasher = Counting()
    plan = build_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    assert hasher.names() == ["IMG_1.mov", "clip.mov"]             # la foto (dimensione unica) no
    entries = {str(e.source.relative_to(tree)): e for e in plan.entries}
    assert entries["b/clip.mov"].is_duplicate
    assert entries["b/clip.mov"].duplicate_of == tree / "a/IMG_1.mov"
    assert not entries["a/IMG_1.mov"].is_duplicate and not entries["a/IMG_1.jpg"].is_duplicate


def test_riordina_i_file_gia_in_destinazione_partecipano(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    make_tree(src, {"in/nuova.jpg": "STESSO", "in/solo.jpg": "UNICO-DAVVERO"})
    make_tree(dst, {"2023_04/vecchia.jpg": "STESSO", "2023_04/altra.jpg": "ALTRA-COSA-QUI"})
    hasher = Counting()
    plan = build_plan(src, dst, resolver=fake_resolver({"nuova.jpg": DAY}), hasher=hasher)
    assert hasher.names() == ["nuova.jpg", "vecchia.jpg"]
    entries = by_name(plan)
    assert entries["nuova.jpg"].is_duplicate
    assert entries["nuova.jpg"].duplicate_of == dst / "2023_04/vecchia.jpg"
    assert entries["solo.jpg"].hash is None


def test_dedupe_non_legge_i_file_con_dimensione_unica_e_il_mov_partecipa(tree):
    make_tree(tree, {"a/IMG_1.jpg": "FOTO-LIVE", "a/IMG_1.mov": "VIDEO", "b/clip_piu_lungo.mov": "VIDEO",
                     "c/u1.jpg": "U", "c/u2.jpg": "UU", "x/o.jpg": "SAME", "y/d.jpg": "SAME"})
    hasher = Counting()
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"o.jpg": OLD}), hasher=hasher)
    assert hasher.names() == ["IMG_1.mov", "clip_piu_lungo.mov", "d.jpg", "o.jpg"]
    names = {e.source.name: e for e in plan.entries}
    assert set(names) == {"clip_piu_lungo.mov", "d.jpg"}
    assert names["d.jpg"].duplicate_of == tree / "x/o.jpg"
    assert names["clip_piu_lungo.mov"].duplicate_of == tree / "a/IMG_1.mov"


def test_seconda_esecuzione_con_cache_su_disco_non_legge_nulla(tree):
    make_tree(tree, {"a/o.jpg": "SAME", "b/d.jpg": "SAME"})
    first = HashCache(store=HashStore([tree]))
    build_plan(tree, resolver=fake_resolver({}), hasher=first)
    first.close()
    assert first.calls == 2
    second = HashCache(store=HashStore([tree]))
    plan = build_plan(tree, resolver=fake_resolver({}), hasher=second)
    dedupe = HashCache(store=HashStore([tree]))
    build_dedupe_plan(tree, resolver=fake_resolver({}), hasher=dedupe)
    assert second.calls == 0 and dedupe.calls == 0
    assert any(e.is_duplicate for e in plan.entries)
