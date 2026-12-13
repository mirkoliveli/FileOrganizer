"""Test del rilevamento duplicati per hash e delle tre azioni."""

from datetime import datetime

from fileorganizer.hashing import HashCache, sha256_file
from fileorganizer.models import DupAction, EntryStatus
from fileorganizer.planner import build_plan, set_entry_action, set_global_action

from .conftest import fake_resolver, make_tree

D = datetime
DAY = D(2023, 4, 15, 10, 0, 0)


def by_name(plan):
    return {e.source.name: e for e in plan.entries}


def test_duplicati_per_contenuto_indipendentemente_dal_nome(tree):
    make_tree(tree, {"a/uno.jpg": "STESSO", "b/due.jpg": "STESSO", "c/tre.jpg": "ALTRO"})
    res = fake_resolver({"uno.jpg": DAY, "due.jpg": DAY, "tre.jpg": DAY})
    entries = by_name(build_plan(tree, resolver=res))
    assert not entries["uno.jpg"].is_duplicate          # il primo (per percorso) è l'originale
    assert entries["due.jpg"].is_duplicate and entries["due.jpg"].duplicate_of == tree / "a/uno.jpg"
    assert not entries["tre.jpg"].is_duplicate
    assert entries["uno.jpg"].hash == sha256_file(tree / "a/uno.jpg")


def test_duplicato_di_un_file_gia_in_destinazione_anche_con_nome_diverso(tree):
    make_tree(tree, {"2023_04/2023_04_15.jpg": "CONTENUTO", "in/nuova.jpg": "CONTENUTO"})
    plan = build_plan(tree, resolver=fake_resolver({"nuova.jpg": DAY}))
    entries = by_name(plan)
    assert entries["nuova.jpg"].is_duplicate
    assert entries["nuova.jpg"].duplicate_of == tree / "2023_04/2023_04_15.jpg"
    assert not entries["2023_04_15.jpg"].is_duplicate          # l'archivio resta com'è


def test_dimensione_uguale_ma_contenuto_diverso_non_e_duplicato(tree):
    make_tree(tree, {"2023_04/x.jpg": "AAAA", "in/y.jpg": "BBBB"})
    assert not build_plan(tree, resolver=fake_resolver({"y.jpg": DAY})).entries[0].is_duplicate


def test_azione_skip_lascia_il_duplicato_e_i_suoi_sidecar(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "b/d.xmp": "x"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}), dup_action=DupAction.SKIP)
    entries = by_name(plan)
    assert entries["d.jpg"].status is EntryStatus.SKIP_DUPLICATE and entries["d.jpg"].target is None
    assert entries["d.xmp"].status is EntryStatus.SKIP_DUPLICATE
    assert entries["o.jpg"].status is EntryStatus.MOVE
    assert plan.summary()["duplicati"] == 1 and plan.summary()["saltati"] == 2


def test_azione_move_manda_in_duplicati_con_nome_originale_e_suffisso(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "c/d.jpg": "S", "duplicati/d.jpg": "preesistente"})
    res = fake_resolver({"o.jpg": DAY, "d.jpg": DAY})
    plan = build_plan(tree, resolver=res, dup_action=DupAction.MOVE)
    moved = sorted(str(e.target.relative_to(tree)) for e in plan.entries
                   if e.source.name == "d.jpg" and e.source.parent.name != "duplicati")
    assert moved == ["duplicati/d_1.jpg", "duplicati/d_2.jpg"]


def test_azione_keep_tratta_il_duplicato_come_file_normale(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY}), dup_action=DupAction.KEEP)
    got = {e.source.name: str(e.target.relative_to(tree)) for e in plan.entries}
    assert got == {"o.jpg": "2023_04/2023_04_15.jpg", "d.jpg": "2023_04/2023_04_15_100000.jpg"}


def test_cambio_azione_globale_e_override_per_singolo_file_ricalcolano(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "c/e.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"o.jpg": DAY, "d.jpg": DAY, "e.jpg": DAY}))
    entries = by_name(plan)
    set_global_action(plan, DupAction.MOVE)
    assert entries["d.jpg"].target == tree / "duplicati/d.jpg"
    set_entry_action(plan, entries["d.jpg"], DupAction.KEEP)
    assert entries["d.jpg"].target.parent.name == "2023_04"
    assert entries["e.jpg"].target == tree / "duplicati/e.jpg"      # l'altro segue ancora il globale
    set_entry_action(plan, entries["d.jpg"], None)
    assert entries["d.jpg"].target == tree / "duplicati/d.jpg"


def test_hashcache_ricalcola_solo_se_il_file_cambia(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"uno")
    cache = HashCache()
    first = cache(path)
    assert cache(path) == first and cache.calls == 1
    path.write_bytes(b"due piu lungo")
    assert cache(path) != first and cache.calls == 2


# ---- riordino: ricontrolla tutto e può eliminare i duplicati --------------------------
def test_riordino_elimina_i_duplicati_cercando_l_originale_dove_e_stato_spostato(tree):
    """L'originale viene spostato nella stessa esecuzione: la verifica lo trova al nuovo posto."""
    from fileorganizer import journal
    from fileorganizer.executor import execute
    make_tree(tree, {"a/o.jpg": "SS", "b/d.jpg": "SS", "b/d.xmp": "x", "c/u.jpg": "UNICO"})
    res = fake_resolver({"o.jpg": DAY, "d.jpg": DAY, "u.jpg": DAY})
    plan = build_plan(tree, resolver=res, dup_action=DupAction.DELETE)
    assert plan.summary()["eliminati"] == 1 and plan.summary()["spazio"] == 0   # size solo in dedupe

    result = execute(plan)
    assert not result.errors and result.deleted == 1 and result.moved == 2
    assert not (tree / "b/d.jpg").exists() and (tree / "b/d.xmp").exists()       # sidecar intatto
    assert (tree / "2023_04/2023_04_15.jpg").read_text() == "SS"
    log = journal.read_log(result.log_path)
    assert log["deleted"][0]["original"] == str(tree / "2023_04/2023_04_15.jpg")  # percorso finale
    assert log["options"]["mode"] == "organize"
    assert journal.last_log(tree) == result.log_path                                # ha spostamenti: annullabile


def test_riordino_con_elimina_non_cancella_se_l_originale_sparisce(tree):
    from fileorganizer.executor import execute
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    res = fake_resolver({"o.jpg": DAY, "d.jpg": DAY})
    plan = build_plan(tree, resolver=res, dup_action=DupAction.DELETE)
    (tree / "a/o.jpg").unlink()                                   # l'originale sparisce prima dell'esecuzione
    result = execute(plan)
    assert (tree / "b/d.jpg").exists() and result.deleted == 0 and result.errors


def test_riordino_rivede_anche_duplicati_e_non_usa_mai_una_copia_di_duplicati_come_originale(tree):
    make_tree(tree, {"duplicati/a.jpg": "S", "x/z.jpg": "S", "duplicati/solo.jpg": "UNICO"})
    res = fake_resolver({"a.jpg": DAY, "z.jpg": DAY, "solo.jpg": D(2021, 5, 6, 7, 8, 9)})
    plan = build_plan(tree, resolver=res, dup_action=DupAction.MOVE)
    entries = {str(e.source.relative_to(tree)): e for e in plan.entries}
    assert not entries["x/z.jpg"].is_duplicate and entries["duplicati/a.jpg"].is_duplicate
    assert entries["duplicati/a.jpg"].status is EntryStatus.IN_PLACE             # già messo da parte
    assert entries["x/z.jpg"].target == tree / "2023_04/2023_04_15.jpg"
    # una copia unica finita in duplicati/ non è un duplicato: va ordinata come ogni altro file
    assert entries["duplicati/solo.jpg"].target == tree / "2021_05/2021_05_06.jpg"


def test_riordino_con_elimina_toglie_anche_i_duplicati_gia_in_duplicati(tree):
    from fileorganizer.executor import execute
    make_tree(tree, {"x/z.jpg": "S", "duplicati/a.jpg": "S"})
    plan = build_plan(tree, resolver=fake_resolver({"z.jpg": DAY, "a.jpg": DAY}),
                      dup_action=DupAction.DELETE)
    result = execute(plan)
    assert result.deleted == 1 and not (tree / "duplicati/a.jpg").exists()
    assert (tree / "2023_04/2023_04_15.jpg").exists()


def test_riordino_un_video_uguale_al_mov_di_una_live_photo_e_un_duplicato(tree):
    """Caso reale: `duplicati/IMG_7125.MOV` era identico al .MOV (sidecar) di `2014_12_02.jpg`."""
    make_tree(tree, {"2014_12/2014_12_02.jpg": "FOTO", "2014_12/2014_12_02.MOV": "VIDEO-LIVE",
                     "duplicati/IMG_7125.MOV": "VIDEO-LIVE"})
    res = fake_resolver({"2014_12_02.jpg": D(2014, 12, 2, 19, 42, 10),
                         "IMG_7125.MOV": D(2014, 12, 2, 19, 42, 10)})
    plan = build_plan(tree, resolver=res, dup_action=DupAction.MOVE)
    entries = {str(e.source.relative_to(tree)): e for e in plan.entries}
    dup = entries["duplicati/IMG_7125.MOV"]
    assert dup.is_duplicate and dup.duplicate_of == tree / "2014_12/2014_12_02.MOV"
    assert dup.status is EntryStatus.IN_PLACE and plan.to_move() == []
    assert not entries["2014_12/2014_12_02.MOV"].is_duplicate       # il sidecar non è mai un duplicato
