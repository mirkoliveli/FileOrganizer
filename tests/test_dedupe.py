"""Test della modalità "solo duplicati": ricerca, scelta dell'originale, sposta, elimina, log."""

import os
import threading
from datetime import datetime

import pytest

from fileorganizer import journal
from fileorganizer.dedupe import build_dedupe_plan
from fileorganizer.executor import execute
from fileorganizer.hashing import sha256_file
from fileorganizer.models import DupAction, EntryStatus
from fileorganizer.planner import PlanCancelled, set_entry_action, set_global_action
from fileorganizer.undo import undo
from fileorganizer.viewmodel import format_rows, format_size, summary_text

from .conftest import fake_resolver, make_tree, snapshot

D = datetime
OLD, NEW = D(2020, 1, 1, 9, 0, 0), D(2023, 4, 15, 10, 0, 0)


def by_path(plan, root):
    """{percorso relativo: voce} del piano."""
    return {str(e.source.relative_to(root)): e for e in plan.entries}


# ---- ricerca -----------------------------------------------------------------
def test_analizza_anche_le_cartelle_gestite(tree):
    """YYYY_MM, senza_data e duplicati vanno riviste: nessun file resta fuori dal confronto."""
    make_tree(tree, {"2023_04/a.jpg": "S", "senza_data/b.jpg": "S", "duplicati/c.jpg": "S",
                     "x/d.jpg": "S", "x/unico.jpg": "UNICO"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"a.jpg": NEW}))
    entries = by_path(plan, tree)
    assert set(entries) == {"senza_data/b.jpg", "duplicati/c.jpg", "x/d.jpg"}
    assert all(e.duplicate_of == tree / "2023_04/a.jpg" for e in entries.values())
    assert all(e.hash == sha256_file(tree / "2023_04/a.jpg") for e in entries.values())


def test_contenuto_diverso_o_dimensione_diversa_non_e_duplicato(tree):
    make_tree(tree, {"a/x.jpg": "AAAA", "b/y.jpg": "BBBB", "c/z.jpg": "CCCCC"})
    assert build_dedupe_plan(tree, resolver=fake_resolver({})).entries == []


def test_legge_solo_i_file_con_dimensione_condivisa(tree):
    make_tree(tree, {"a.jpg": "AAAA", "b.jpg": "AAAA", "c.jpg": "BBBBB"})
    letti = []

    def hasher(path):
        letti.append(path.name)
        return sha256_file(path)
    build_dedupe_plan(tree, resolver=fake_resolver({}), hasher=hasher)
    assert sorted(letti) == ["a.jpg", "b.jpg"]


def test_file_vuoti_hard_link_e_link_simbolici_non_sono_duplicati(tree):
    make_tree(tree, {"v1.jpg": "", "v2.jpg": "", "a/o.jpg": "S"})
    os.link(tree / "a/o.jpg", tree / "hard.jpg")
    os.symlink(tree / "a/o.jpg", tree / "link.jpg")
    plan = build_dedupe_plan(tree, resolver=fake_resolver({}))
    assert plan.entries == []
    assert any("link simbolici" in n for n in plan.notes)


def test_interruzione_durante_la_ricerca(tree):
    make_tree(tree, {"a.jpg": "S", "b.jpg": "S"})
    stop = threading.Event()
    stop.set()
    with pytest.raises(PlanCancelled):
        build_dedupe_plan(tree, resolver=fake_resolver({}), cancel_event=stop)


# ---- scelta dell'originale ----------------------------------------------------
def test_originale_e_la_copia_con_data_piu_vecchia(tree):
    make_tree(tree, {"n/nuova.jpg": "S", "o/vecchia.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"nuova.jpg": NEW, "vecchia.jpg": OLD}))
    assert [e.source.name for e in plan.entries] == ["nuova.jpg"]
    assert plan.entries[0].duplicate_of == tree / "o/vecchia.jpg"


def test_a_parita_di_data_vince_il_nome_piu_corto(tree):
    make_tree(tree, {"a/nome_molto_lungo.jpg": "S", "b/x.jpg": "S", "c/nome_medio.jpg": "S"})
    res = fake_resolver({"nome_molto_lungo.jpg": NEW, "x.jpg": NEW, "nome_medio.jpg": NEW})
    plan = build_dedupe_plan(tree, resolver=res)
    assert {e.duplicate_of for e in plan.entries} == {tree / "b/x.jpg"}
    assert len(plan.entries) == 2


def test_chi_ha_una_data_batte_chi_non_ce_l_ha(tree):
    make_tree(tree, {"a/senza_data_ma_nome_corto.jpg": "S", "b/lungo_con_data.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"lungo_con_data.jpg": NEW}))
    assert [e.source.name for e in plan.entries] == ["senza_data_ma_nome_corto.jpg"]


def test_una_copia_gia_in_duplicati_non_e_mai_l_originale_se_ce_n_e_una_fuori(tree):
    make_tree(tree, {"duplicati/a.jpg": "S", "x/zzzzzzzzzz.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"a.jpg": OLD, "zzzzzzzzzz.jpg": NEW}))
    assert [str(e.source.relative_to(tree)) for e in plan.entries] == ["duplicati/a.jpg"]


# ---- azione "sposta" ------------------------------------------------------------
def test_sposta_in_duplicati_col_nome_attuale_e_con_i_sidecar(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "b/d.xmp": "x", "c/d.jpg": "S",
                     "duplicati/d.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"o.jpg": OLD}))
    entries = by_path(plan, tree)
    rel = lambda e: str(e.target.relative_to(tree))
    assert entries["duplicati/d.jpg"].status is EntryStatus.IN_PLACE       # già a posto
    assert rel(entries["b/d.jpg"]) == "duplicati/d_1.jpg"
    assert rel(entries["b/d.xmp"]) == "duplicati/d_1.xmp"                  # il sidecar segue
    assert rel(entries["c/d.jpg"]) == "duplicati/d_2.jpg"
    assert "a/o.jpg" not in entries                                        # l'originale non si tocca


def test_sposta_poi_undo_ripristina_tutto(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "b/d.xmp": "x"})
    before = snapshot(tree)
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"o.jpg": OLD}))
    result = execute(plan)
    assert result.moved == 2 and (tree / "duplicati/d.jpg").exists() and not (tree / "b").exists()
    assert undo(result.log_path).ok
    assert snapshot(tree) == before


# ---- azione "elimina" --------------------------------------------------------------
def test_elimina_solo_la_copia_e_scrive_tutto_nel_log(tree):
    make_tree(tree, {"2023_04/o.jpg": "SS", "2023_05/d.jpg": "SS", "2023_05/d.xmp": "x",
                     "2023_06/d2.jpg": "SS", "altro/u.jpg": "UNICO"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    assert plan.summary()["eliminati"] == 2 and plan.summary()["spazio"] == 4
    result = execute(plan)

    assert (tree / "2023_04/o.jpg").read_text() == "SS"                   # originale intatto
    assert (tree / "altro/u.jpg").exists()
    assert not (tree / "2023_05/d.jpg").exists() and not (tree / "2023_06/d2.jpg").exists()
    assert (tree / "2023_05/d.xmp").exists()                              # sidecar mai eliminato
    assert not (tree / "2023_06").exists()                                # cartella vuota rimossa
    assert result.deleted == 2 and result.freed_bytes == 4 and not result.errors

    log = journal.read_log(result.log_path)
    assert log["status"] == "completed" and log["options"]["mode"] == "duplicates"
    assert {d["path"] for d in log["deleted"]} == {str(tree / "2023_05/d.jpg"),
                                                   str(tree / "2023_06/d2.jpg")}
    first = log["deleted"][0]
    assert first["original"] == str(tree / "2023_04/o.jpg") and first["size"] == 2
    assert first["hash"] == sha256_file(tree / "2023_04/o.jpg") and first["verified"] == "byte_a_byte"
    assert str(tree / "2023_06") in log["removed_dirs"]
    assert {"path": str(tree / "2023_05/d.xmp"), "reason": "sidecar_kept",
            "duplicate_of": str(tree / "2023_04/o.jpg")} in log["skipped"]


def test_rimuove_anche_le_cartelle_gestite_rimaste_vuote(tree):
    make_tree(tree, {"a/o.jpg": "S", "duplicati/d.jpg": "S", "senza_data/s.jpg": "S"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    execute(plan)
    assert (tree / "a/o.jpg").exists()
    assert not (tree / "duplicati").exists() and not (tree / "senza_data").exists()
    assert (tree / ".fileorganizer").is_dir()                             # il log resta


def test_non_elimina_se_il_contenuto_cambia_dopo_l_anteprima(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    (tree / "b/d.jpg").write_text("T")                                    # stessa dimensione
    result = execute(plan)
    assert (tree / "b/d.jpg").read_text() == "T" and result.deleted == 0
    assert "contenuto non coincide" in result.errors[0]["message"]


def test_non_elimina_se_l_originale_e_sparito(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    (tree / "a/o.jpg").unlink()
    result = execute(plan)
    assert (tree / "b/d.jpg").exists() and result.deleted == 0
    assert "originale non trovato" in result.errors[0]["message"]


def test_non_elimina_mai_l_ultima_copia_se_l_originale_e_tra_i_file_da_eliminare(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    plan.entries[0].duplicate_of = plan.entries[0].source               # stato incoerente
    result = execute(plan)
    assert (tree / "b/d.jpg").exists() and result.deleted == 0


def test_dry_run_non_tocca_nulla(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    before = snapshot(tree)
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    result = execute(plan, dry_run=True)
    assert result.deleted == 1 and result.freed_bytes == 1 and snapshot(tree) == before
    assert not (tree / ".fileorganizer").exists()


def test_log_con_sole_eliminazioni_non_e_annullabile(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    execute(plan)
    assert journal.last_log(tree) is None


def test_undo_avvisa_che_le_eliminazioni_non_tornano(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S", "c/e.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"o.jpg": OLD}))
    set_entry_action(plan, [e for e in plan.entries if e.source.name == "d.jpg"][0],
                     DupAction.DELETE)                                    # una elimina, una sposta
    result = execute(plan)
    assert result.deleted == 1 and result.moved == 1
    undone = undo(result.log_path)
    assert undone.restored == 1 and undone.deleted_not_restored == 1
    assert (tree / "c/e.jpg").exists() and not (tree / "b/d.jpg").exists()


# ---- azioni e anteprima --------------------------------------------------------------
def test_cambio_azione_globale_ricalcola(tree):
    make_tree(tree, {"a/o.jpg": "S", "b/d.jpg": "S"})
    plan = build_dedupe_plan(tree, resolver=fake_resolver({"o.jpg": OLD}))
    assert plan.entries[0].status is EntryStatus.MOVE and plan.to_delete() == []
    set_global_action(plan, DupAction.DELETE)
    assert plan.entries[0].status is EntryStatus.DELETE and plan.entries[0].target is None
    assert plan.has_work()


def test_anteprima_etichette_e_riepilogo(tree):
    make_tree(tree, {"a/o.jpg": "S" * 1536, "b/d.jpg": "S" * 1536, "b/d.xmp": "x"})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=fake_resolver({"o.jpg": OLD}))
    rows = {r.entry.source.name: r for r in format_rows(plan)}
    assert rows["d.jpg"].values[4] == "Elimina definitivamente" and "elimina" in rows["d.jpg"].tags
    assert "Elimina definitivamente" in rows["d.jpg"].values[3]
    assert rows["d.xmp"].values[4] == "Resta (sidecar non eliminato)"
    assert summary_text(plan.summary()).endswith("Eliminati: 1 (spazio: 1.5 KB)")
    assert any("sidecar" in note for note in plan.notes)


def test_format_size():
    assert format_size(0) == "0 B" and format_size(1023) == "1023 B"
    assert format_size(1024) == "1.0 KB" and format_size(5 * 1024 ** 3) == "5.0 GB"
    assert format_size(2 * 1024 ** 4) == "2.0 TB"


def test_un_video_uguale_al_mov_di_una_live_photo_e_un_duplicato_ma_il_sidecar_non_si_tocca(tree):
    make_tree(tree, {"2014_12/2014_12_02.jpg": "FOTO", "2014_12/2014_12_02.MOV": "VIDEO-LIVE",
                     "altro/IMG_7125.MOV": "VIDEO-LIVE"})
    res = fake_resolver({"2014_12_02.jpg": OLD, "2014_12_02.MOV": OLD, "IMG_7125.MOV": NEW})
    plan = build_dedupe_plan(tree, DupAction.DELETE, resolver=res)
    assert [str(e.source.relative_to(tree)) for e in plan.entries] == ["altro/IMG_7125.MOV"]
    assert plan.entries[0].duplicate_of == tree / "2014_12/2014_12_02.MOV"
    execute(plan)
    assert (tree / "2014_12/2014_12_02.MOV").exists() and not (tree / "altro/IMG_7125.MOV").exists()
