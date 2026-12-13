"""Test del piano: percorsi di arrivo, collisioni, senza data, sidecar, purezza."""

from datetime import datetime

from fileorganizer.models import DateSource, EntryStatus
from fileorganizer.planner import build_plan, resolve_dest

from .conftest import fake_resolver, make_tree, snapshot

D = datetime


def targets(plan, root):
    """{percorso sorgente relativo: percorso di arrivo relativo (o None)}."""
    return {str(e.source.relative_to(plan.source_root)):
            (str(e.target.relative_to(root)) if e.target else None) for e in plan.entries}


def test_destinazione_di_default_e_l_origine(tmp_path):
    assert resolve_dest(tmp_path, None) == tmp_path
    assert resolve_dest(tmp_path, "  ") == tmp_path
    assert resolve_dest(tmp_path, str(tmp_path / "out")) == tmp_path / "out"


def test_percorso_anno_mese_giorno_con_estensione_preservata(tree):
    make_tree(tree, {"a/IMG_1.JPG": "1", "b/v.Mp4": "2"})
    res = fake_resolver({"IMG_1.JPG": D(2023, 4, 15, 10, 20, 30), "v.Mp4": D(2021, 12, 1, 8, 0, 0)})
    plan = build_plan(tree, resolver=res)
    assert targets(plan, tree) == {"a/IMG_1.JPG": "2023_04/2023_04_15.JPG",
                                   "b/v.Mp4": "2021_12/2021_12_01.Mp4"}


def test_destinazione_diversa_dall_origine(tree, tmp_path):
    make_tree(tree, {"x.jpg": "1"})
    out = tmp_path / "out"
    plan = build_plan(tree, out, resolver=fake_resolver({"x.jpg": D(2020, 2, 3, 1, 1, 1)}))
    assert plan.entries[0].target == out / "2020_02" / "2020_02_03.jpg"


def test_collisione_stesso_giorno_aggiunge_ora_poi_contatore(tree):
    make_tree(tree, {"a.jpg": "1", "b.jpg": "2", "c.jpg": "3", "d.jpg": "4"})
    res = fake_resolver({"a.jpg": D(2023, 4, 15, 9, 0, 0), "b.jpg": D(2023, 4, 15, 10, 0, 0),
                         "c.jpg": D(2023, 4, 15, 10, 0, 0), "d.jpg": D(2023, 4, 15, 10, 0, 0)})
    plan = build_plan(tree, resolver=res)
    assert targets(plan, tree) == {
        "a.jpg": "2023_04/2023_04_15.jpg",
        "b.jpg": "2023_04/2023_04_15_100000.jpg",
        "c.jpg": "2023_04/2023_04_15_100000_2.jpg",
        "d.jpg": "2023_04/2023_04_15_100000_3.jpg",
    }


def test_collisione_che_differisce_solo_per_maiuscole_estensione(tree):
    """Regressione: su exFAT `.JPG` e `.jpg` sono lo stesso file (84 errori nel log reale)."""
    make_tree(tree, {"a/x.JPG": "1", "b/y.jpg": "2"})
    when = D(2014, 8, 31, 10, 0, 0)
    plan = build_plan(tree, resolver=fake_resolver({"x.JPG": when, "y.jpg": when}))
    assert targets(plan, tree) == {"a/x.JPG": "2014_08/2014_08_31.JPG",
                                   "b/y.jpg": "2014_08/2014_08_31_100000.jpg"}


def test_nome_gia_presente_su_disco_conta_come_collisione(tree):
    make_tree(tree, {"2023_04/2023_04_15.jpg": "esistente", "nuovo/n.jpg": "diverso"})
    res = fake_resolver({"n.jpg": D(2023, 4, 15, 7, 8, 9),
                         "2023_04_15.jpg": D(2023, 4, 15, 6, 0, 0)})
    plan = build_plan(tree, resolver=res)
    assert targets(plan, tree) == {"nuovo/n.jpg": "2023_04/2023_04_15_070809.jpg",
                                   "2023_04/2023_04_15.jpg": "2023_04/2023_04_15.jpg"}


def test_senza_data_in_cartella_dedicata_con_suffisso_numerico(tree):
    make_tree(tree, {"a/x.jpg": "1", "b/x.jpg": "2", "senza_data/x.jpg": "gia"})
    plan = build_plan(tree, resolver=fake_resolver({}))
    got = targets(plan, tree)
    assert got == {"a/x.jpg": "senza_data/x_1.jpg", "b/x.jpg": "senza_data/x_2.jpg",
                   "senza_data/x.jpg": "senza_data/x.jpg"}
    assert all(e.date_source is DateSource.NONE and e.no_date for e in plan.entries)


def test_sidecar_prendono_la_base_del_principale_anche_con_collisione(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x", "a/IMG_1.aae": "y", "a/IMG_1.MOV": "live",
                     "b/IMG_2.jpg": "2", "b/IMG_2.XMP": "z"})
    res = fake_resolver({"IMG_1.jpg": D(2023, 4, 15, 9, 0, 0), "IMG_2.jpg": D(2023, 4, 15, 10, 0, 0)})
    plan = build_plan(tree, resolver=res)
    assert targets(plan, tree) == {
        "a/IMG_1.jpg": "2023_04/2023_04_15.jpg", "a/IMG_1.aae": "2023_04/2023_04_15.aae",
        "a/IMG_1.xmp": "2023_04/2023_04_15.xmp", "a/IMG_1.MOV": "2023_04/2023_04_15.MOV",
        "b/IMG_2.jpg": "2023_04/2023_04_15_100000.jpg", "b/IMG_2.XMP": "2023_04/2023_04_15_100000.XMP",
    }
    assert {e.group_id for e in plan.entries if e.source.stem == "IMG_1"} == {plan.entries[0].group_id}


def test_collisione_di_un_sidecar_sposta_tutto_il_gruppo_alla_base_successiva(tree):
    make_tree(tree, {"2023_04/2023_04_15.xmp": "occupa", "a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x"})
    plan = build_plan(tree, resolver=fake_resolver({"IMG_1.jpg": D(2023, 4, 15, 9, 0, 0)}))
    assert targets(plan, tree) == {"a/IMG_1.jpg": "2023_04/2023_04_15_090000.jpg",
                                   "a/IMG_1.xmp": "2023_04/2023_04_15_090000.xmp"}


def test_sidecar_orfano_non_viene_toccato_e_mov_senza_foto_e_un_video(tree):
    make_tree(tree, {"sola.xmp": "x", "clip.mov": "v", "clip.xmp": "s"})
    plan = build_plan(tree, resolver=fake_resolver({"clip.mov": D(2022, 5, 6, 1, 2, 3)}))
    assert targets(plan, tree) == {"clip.mov": "2022_05/2022_05_06.mov", "clip.xmp": "2022_05/2022_05_06.xmp"}
    assert not any(e.source.name == "sola.xmp" for e in plan.entries)


def test_piano_deterministico(tree):
    make_tree(tree, {f"d{i}/f{i}.jpg": str(i) for i in range(6)})
    res = fake_resolver({f"f{i}.jpg": D(2023, 1, 1, 0, 0, 0) for i in range(6)})
    first = targets(build_plan(tree, resolver=res), tree)
    assert first == targets(build_plan(tree, resolver=res), tree)


def test_costruire_il_piano_non_modifica_nulla(tree):
    make_tree(tree, {"a/IMG_1.jpg": "1", "a/IMG_1.xmp": "x", "b/IMG_2.jpg": "1", "vuota/": ""})
    before = snapshot(tree)
    build_plan(tree, resolver=fake_resolver({"IMG_1.jpg": D(2023, 4, 15, 9, 0, 0)}))
    assert snapshot(tree) == before


def test_seconda_esecuzione_e_idempotente_ricontrolla_tutto_ma_non_muove_nulla(tree):
    """Ogni operazione ricontrolla TUTTO l'albero; i file già al posto restano "già a posto"."""
    make_tree(tree, {"2023_04/2023_04_15.jpg": "1", "senza_data/x.jpg": "2"})
    plan = build_plan(tree, resolver=fake_resolver({"2023_04_15.jpg": D(2023, 4, 15, 9, 0, 0)}))
    assert len(plan.entries) == 2 and plan.to_move() == []
    assert all(e.status is EntryStatus.IN_PLACE for e in plan.entries)


def test_file_ordinato_nella_cartella_sbagliata_viene_ricontrollato_e_spostato(tree):
    make_tree(tree, {"2014_08/2014_08_31.jpg": "1", "senza_data/foto_con_data.jpg": "2"})
    res = fake_resolver({"2014_08_31.jpg": D(2015, 3, 2, 8, 0, 0),
                         "foto_con_data.jpg": D(2016, 1, 5, 8, 0, 0)})
    assert targets(build_plan(tree, resolver=res), tree) == {
        "2014_08/2014_08_31.jpg": "2015_03/2015_03_02.jpg",
        "senza_data/foto_con_data.jpg": "2016_01/2016_01_05.jpg"}


def test_seconda_esecuzione_dopo_il_riordino_non_sposta_nulla(tree):
    from fileorganizer.executor import execute
    make_tree(tree, {"a/x.jpg": "1", "b/y.jpg": "2", "c/z.jpg": "3"})
    res = fake_resolver({"x.jpg": D(2023, 4, 15, 9, 0, 0), "y.jpg": D(2023, 4, 15, 10, 0, 0)})
    execute(build_plan(tree, resolver=res))
    again = build_plan(tree, resolver=fake_resolver({
        "2023_04_15.jpg": D(2023, 4, 15, 9, 0, 0), "2023_04_15_100000.jpg": D(2023, 4, 15, 10, 0, 0)}))
    assert again.to_move() == []


def test_file_gia_al_suo_posto_e_segnato_in_place(tree, tmp_path):
    out = tmp_path / "out"
    make_tree(out, {"2023_04/2023_04_15.jpg": "1"})
    # sorgente dentro la destinazione, in una cartella non gestita: mai in place
    src = out / "2023_04"
    plan = build_plan(src, out, resolver=fake_resolver({"2023_04_15.jpg": D(2023, 4, 15, 1, 1, 1)}))
    assert plan.entries[0].status is EntryStatus.IN_PLACE
    assert plan.entries[0].target == src / "2023_04_15.jpg"


def test_avviso_se_ffprobe_manca(tree):
    from fileorganizer.dates import DateResolver, FfprobeReader

    def missing(cmd, **kw):
        raise FileNotFoundError
    make_tree(tree, {"v.mp4": "v"})
    res = DateResolver(video=FfprobeReader(runner=missing), name=lambda p: None,
                       mtime=lambda p: D(2023, 1, 1))
    plan = build_plan(tree, resolver=res)
    assert any("ffprobe" in note for note in plan.notes)
    assert plan.entries[0].date_source is DateSource.MTIME
