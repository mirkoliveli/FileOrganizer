"""Controllo date: futuro rifiutato, intervallo di anni, cascata, date sospette."""

import io
from datetime import datetime
from pathlib import Path

import pytest

from fileorganizer import cli
from fileorganizer.dates import DateResolver, filename_date, parse_year_interval
from fileorganizer.dedupe import build_dedupe_plan
from fileorganizer.models import DateSource
from fileorganizer.planner import build_plan
from fileorganizer.viewmodel import filter_rows, format_rows, source_label, summary_text

from .conftest import D, make_tree

NOW = D(2026, 6, 1, 12, 0, 0)
FUTURE = D(2071, 3, 4, 5, 6, 7)
CLOCK = lambda: NOW


def resolver(exif=None, video=None, name=None, mtime=None, **kw):
    """Resolver con una data fissa per ciascuna fonte (None = nessun dato)."""
    return DateResolver(exif=lambda p: exif, video=lambda p: video, name=lambda p: name,
                        mtime=lambda p: mtime, clock=CLOCK, **kw)


# ---- A1: futuro -------------------------------------------------------------
@pytest.mark.parametrize("source", ["exif", "video", "name", "mtime"])
def test_data_futura_rifiutata_per_ogni_fonte(source):
    path = Path("x.mp4" if source == "video" else "x.jpg")
    dates = {"mtime": D(2020, 1, 1) if source != "mtime" else None, source: FUTURE}
    r = resolver(**dates)
    date, how, dropped = r.resolve_detailed(path)
    if source == "mtime":
        assert (date, how) == (None, DateSource.NONE)
    else:
        assert (date, how) == (D(2020, 1, 1), DateSource.MTIME)
    assert dropped == (DateSource(
        {"exif": "exif", "video": "video_meta", "name": "filename", "mtime": "mtime"}[source]),)


def test_tolleranza_di_un_giorno_e_orologio_iniettato():
    assert resolver(exif=NOW.replace(day=2)).resolve(Path("a.jpg"))[1] is DateSource.EXIF
    assert resolver(exif=NOW.replace(day=3)).resolve(Path("a.jpg"))[1] is DateSource.NONE


def test_nome_instagram_anno_passato_e_futuro(tmp_path):
    past = filename_date(tmp_path / "VID_19840315_101010_abc.mp4")
    future = filename_date(tmp_path / "VID_20710315_101010_abc.mp4")
    assert past == D(1984, 3, 15, 10, 10, 10) and future == D(2071, 3, 15, 10, 10, 10)
    r = DateResolver(video=lambda p: None, mtime=lambda p: D(2022, 5, 5), clock=CLOCK)
    assert r.resolve(tmp_path / "VID_20710315_101010_abc.mp4") == (D(2022, 5, 5),
                                                                   DateSource.MTIME)
    ranged = DateResolver(video=lambda p: None, mtime=lambda p: D(2022, 5, 5), clock=CLOCK,
                          min_year=2020, max_year=2024)
    found = ranged.resolve_detailed(tmp_path / "VID_19840315_101010_abc.mp4")
    assert found == (D(2022, 5, 5), DateSource.MTIME, (DateSource.FILENAME,))


# ---- A2: intervallo ----------------------------------------------------------
def test_intervallo_scarta_e_passa_alla_fonte_successiva():
    r = resolver(exif=D(2015, 1, 1), name=D(2021, 2, 2), mtime=D(2022, 3, 3),
                 min_year=2020, max_year=2024)
    assert r.resolve_detailed(Path("a.jpg")) == (D(2021, 2, 2), DateSource.FILENAME,
                                                  (DateSource.EXIF,))


def test_nessuna_fonte_valida_va_in_senza_data():
    r = resolver(exif=D(2015, 1, 1), name=D(2019, 2, 2), mtime=D(2030, 3, 3), max_year=2024,
                 min_year=2020)
    assert r.resolve_detailed(Path("a.jpg")) == (None, DateSource.NONE, (
        DateSource.EXIF, DateSource.FILENAME, DateSource.MTIME))


def test_un_solo_limite_e_senza_intervallo_nulla_cambia():
    assert resolver(exif=D(2015, 1, 1)).resolve(Path("a.jpg")) == (D(2015, 1, 1), DateSource.EXIF)
    assert resolver(exif=D(2015, 1, 1), min_year=2016, mtime=D(2017, 1, 1)).resolve(
        Path("a.jpg"))[1] is DateSource.MTIME
    assert resolver(exif=D(2015, 1, 1), max_year=2016).resolve(Path("a.jpg"))[1] is DateSource.EXIF
    # sotto il 1971 senza intervallo: scarto silenzioso come prima (non registrato)
    assert resolver(exif=D(1970, 1, 1), mtime=D(2020, 1, 1)).resolve_detailed(Path("a.jpg")) == (
        D(2020, 1, 1), DateSource.MTIME, ())


def test_parse_year_interval():
    assert parse_year_interval("", None) == (None, None)
    assert parse_year_interval(" 2020 ", "2024") == (2020, 2024)
    for bad in (("abc", ""), ("", "20x4"), ("2025", "2020"), ("0", ""), ("", "10000")):
        with pytest.raises(ValueError):
            parse_year_interval(*bad)


def test_piano_riordina_con_intervallo_e_sidecar_ereditano(tree):
    make_tree(tree, {"a.jpg": "1", "a.xmp": "x", "b.jpg": "2"})
    res = DateResolver(exif=lambda p: D(2015, 1, 1) if p.name == "a.jpg" else D(2021, 1, 1),
                       name=lambda p: None, mtime=lambda p: D(2022, 2, 2), clock=CLOCK,
                       min_year=2020, max_year=2024)
    plan = build_plan(tree, resolver=res)
    by = {e.source.name: e for e in plan.entries}
    assert by["a.jpg"].date == D(2022, 2, 2) and by["a.jpg"].discarded_sources == (DateSource.EXIF,)
    assert by["a.xmp"].suspicious and by["a.xmp"].discarded_sources == (DateSource.EXIF,)
    assert by["a.xmp"].date == D(2022, 2, 2)
    assert by["a.jpg"].suspicious and not by["b.jpg"].suspicious
    assert plan.summary()["sospette"] == 1  # sidecar non contati


def test_nessuna_fonte_valida_nel_piano_finisce_in_senza_data(tree):
    make_tree(tree, {"a.jpg": "1"})
    res = DateResolver(exif=lambda p: None, name=lambda p: None, mtime=lambda p: D(2010, 1, 1),
                       clock=CLOCK, min_year=2020)
    plan = build_plan(tree, resolver=res)
    assert plan.entries[0].target.parent.name == "senza_data"
    assert plan.entries[0].discarded_sources == (DateSource.MTIME,)


def test_solo_duplicati_usa_l_intervallo_per_la_data(tree):
    make_tree(tree, {"a/x.jpg": "SAME", "b/y.jpg": "SAME"})
    res = DateResolver(exif=lambda p: D(2010, 1, 1), name=lambda p: None,
                       mtime=lambda p: D(2022, 1, 1), clock=CLOCK, min_year=2020)
    plan = build_dedupe_plan(tree, resolver=res)
    assert len(plan.entries) == 1
    assert plan.entries[0].date == D(2022, 1, 1)
    assert plan.entries[0].discarded_sources == (DateSource.EXIF,) and plan.entries[0].suspicious


def test_build_plan_crea_il_resolver_con_gli_anni(tree):
    make_tree(tree, {"IMG_19840101_000000.jpg": "1"})
    plan = build_plan(tree, min_year=2000)
    entry = plan.entries[0]
    assert entry.discarded_sources[:1] == (DateSource.FILENAME,) and entry.suspicious


# ---- viewmodel ---------------------------------------------------------------
def test_etichetta_fonte_scartata(tree):
    make_tree(tree, {"a.jpg": "1"})
    res = DateResolver(exif=lambda p: None, name=lambda p: D(1984, 1, 1),
                       mtime=lambda p: D(2022, 1, 1), clock=CLOCK, min_year=2020)
    plan = build_plan(tree, resolver=res)
    assert source_label(plan.entries[0]) == "Data modifica (nome fuori intervallo)"
    assert format_rows(plan)[0].values[4] == "Data modifica (nome fuori intervallo)"
    assert "sospetta" in format_rows(plan)[0].tags


def test_summary_text_sospette_solo_se_maggiori_di_zero():
    base = {"spostati": 1, "saltati": 0, "duplicati": 0, "senza_data": 0, "errori": 0}
    plain = summary_text(base)
    assert summary_text({**base, "sospette": 0}) == plain
    assert summary_text({**base, "sospette": 3}) == plain + " | Sospette: 3"


# ---- A3: sospette senza intervallo ---------------------------------------------
def _many(tree, count, odd_years):
    names = {f"f{i:03d}.jpg": "x" * (i + 1) for i in range(count)}
    make_tree(tree, names)
    odd = dict(zip(sorted(names)[:len(odd_years)], odd_years))
    return DateResolver(exif=lambda p: D(odd.get(p.name, 2022), 5, 5), name=lambda p: None,
                        mtime=lambda p: None, clock=CLOCK)


def test_sospette_senza_intervallo_percentile(tree):
    res = _many(tree, 120, [1984, 2009])
    res.exif = lambda p, base=res.exif: (
        D(1984, 5, 5) if p.name == "f000.jpg" else D(2009, 5, 5) if p.name == "f001.jpg"
        else D(2020 + int(p.stem[1:]) % 5, 5, 5))
    plan = build_plan(tree, resolver=res)
    flagged = sorted(e.source.name for e in plan.entries if e.suspicious)
    assert flagged == ["f000.jpg", "f001.jpg"]
    assert plan.summary()["sospette"] == 2


def test_meno_di_50_file_datati_nessuna_segnalazione(tree):
    res = _many(tree, 49, [1984])
    plan = build_plan(tree, resolver=res)
    assert not any(e.suspicious for e in plan.entries)
    assert "sospette" in plan.summary() and plan.summary()["sospette"] == 0


def test_sidecar_eredita_sospetta_senza_intervallo(tree):
    res = _many(tree, 60, [1984])
    make_tree(tree, {"f000.xmp": "s"})
    plan = build_plan(tree, resolver=res)
    flags = {e.source.name: e.suspicious for e in plan.entries}
    assert flags["f000.jpg"] and flags["f000.xmp"] and not flags["f001.jpg"]


def test_filtro_solo_sospette_mantiene_gli_iid(tree):
    res = _many(tree, 60, [1984])
    plan = build_plan(tree, resolver=res)
    rows = format_rows(plan)
    assert len(filter_rows(rows, False)) == len(rows)
    shown = filter_rows(rows, True)
    assert [plan.entries[i].source.name for i, _row in shown] == ["f000.jpg"]
    assert all(plan.entries[i] is row.entry for i, row in shown)


# ---- CLI ----------------------------------------------------------------------
def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, out=out, err=err, input_fn=lambda _p: "s")
    return code, out.getvalue(), err.getvalue()


def test_cli_opzioni_anni_e_sospetta(tree):
    make_tree(tree, {"IMG_20200101_000000.jpg": "1"})
    code, out, _err = run(["organize", str(tree), "--dry-run", "--max-year", "2010"])
    assert code == 0
    assert "Nessuna (nome, data modifica fuori intervallo) (sospetta)" in out
    assert "Sospette: 1" in out
    code, out, _err = run(["organize", str(tree), "--dry-run"])
    assert code == 0 and "sospett" not in out.lower()


@pytest.mark.parametrize("command", ["organize", "duplicates"])
@pytest.mark.parametrize("opts", [["--min-year", "abc"], ["--max-year", "x"],
                                  ["--min-year", "2025", "--max-year", "2020"]])
def test_cli_anni_non_validi_exit_2(tree, command, opts):
    code, out, err = run([command, str(tree), "--dry-run", *opts])
    assert code == 2 and "Errore:" in err and out == ""


def test_cli_duplicates_accetta_gli_anni(tree):
    make_tree(tree, {"a/x.jpg": "SAME", "b/y.jpg": "SAME"})
    code, _out, _err = run(["duplicates", str(tree), "--dry-run", "--min-year", "2000",
                            "--max-year", "2100"])
    assert code == 0


def test_is_valid_date_tolleranza_un_giorno():
    """`is_valid_date` accetta fino a now + 1 giorno e rifiuta il futuro oltre e il pre-1971."""
    from fileorganizer.dates import is_valid_date
    now = datetime(2025, 6, 1, 12, 0)
    assert is_valid_date(datetime(2025, 6, 2, 11, 0), now)
    assert not is_valid_date(datetime(2025, 6, 3, 12, 0), now)
    assert not is_valid_date(datetime(1970, 1, 1), now)
    assert not is_valid_date(None, now)
