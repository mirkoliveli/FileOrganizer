"""Test della cascata di determinazione della data."""

import json
import subprocess
from datetime import datetime
from types import SimpleNamespace

import exifread

from fileorganizer.dates import (DateResolver, FfprobeReader, exif_date, filename_date,
                                 mtime_date)
from fileorganizer.models import DateSource

from .conftest import make_exif_jpeg


def run_returning(payload, code=0):
    """Runner finto di ffprobe che restituisce il JSON indicato."""
    def runner(cmd, **kwargs):
        return SimpleNamespace(returncode=code, stdout=json.dumps(payload))
    return runner


# ---- EXIF ---------------------------------------------------------------------
def test_exif_vero_file_preferisce_datetimeoriginal(tmp_path):
    path = tmp_path / "a.jpg"
    make_exif_jpeg(path, original=datetime(2020, 1, 2, 3, 4, 5), digitized=datetime(2021, 6, 7, 8, 9, 10))
    assert exif_date(path) == datetime(2020, 1, 2, 3, 4, 5)


def test_exif_vero_file_ripiega_su_createdate(tmp_path):
    path = tmp_path / "a.jpg"
    make_exif_jpeg(path, digitized=datetime(2021, 6, 7, 8, 9, 10))
    assert exif_date(path) == datetime(2021, 6, 7, 8, 9, 10)


def test_exif_mock_originale_batte_createdate(tmp_path, monkeypatch):
    tags = {"EXIF DateTimeOriginal": "2019:05:06 07:08:09", "EXIF DateTimeDigitized": "2022:01:01 00:00:00"}
    monkeypatch.setattr(exifread, "process_file", lambda f, details=False: tags)
    path = tmp_path / "a.jpg"
    path.write_bytes(b"x")
    assert exif_date(path) == datetime(2019, 5, 6, 7, 8, 9)


def test_exif_zeri_malformato_o_errore_lettura_danno_none(tmp_path, monkeypatch):
    path = tmp_path / "a.jpg"
    path.write_bytes(b"x")
    monkeypatch.setattr(exifread, "process_file",
                        lambda f, details=False: {"EXIF DateTimeOriginal": "0000:00:00 00:00:00",
                                                  "EXIF DateTimeDigitized": "boh"})
    assert exif_date(path) is None

    def boom(f, details=False):
        raise ValueError("corrotto")
    monkeypatch.setattr(exifread, "process_file", boom)
    assert exif_date(path) is None
    assert exif_date(tmp_path / "inesistente.jpg") is None


# ---- ffprobe ------------------------------------------------------------------
def test_video_creation_time_mantiene_ora_scritta_senza_fuso(tmp_path):
    reader = FfprobeReader(runner=run_returning({"format": {"tags": {"creation_time": "2023-04-15T10:20:30.000000Z"}}}))
    assert reader(tmp_path / "v.mp4") == datetime(2023, 4, 15, 10, 20, 30)


def test_video_usa_tag_degli_stream_se_manca_il_container(tmp_path):
    payload = {"format": {}, "streams": [{}, {"tags": {"creation_time": "2022-01-02 03:04:05"}}]}
    assert FfprobeReader(runner=run_returning(payload))(tmp_path / "v.mp4") == datetime(2022, 1, 2, 3, 4, 5)


def test_ffprobe_assente_segna_missing_e_non_solleva(tmp_path):
    def missing(cmd, **kwargs):
        raise FileNotFoundError("ffprobe")
    reader = FfprobeReader(runner=missing)
    assert reader(tmp_path / "v.mp4") is None
    assert reader.missing is True


def test_ffprobe_errore_timeout_o_json_invalido_danno_none(tmp_path):
    assert FfprobeReader(runner=run_returning({}, code=1))(tmp_path / "v.mp4") is None

    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 15)
    assert FfprobeReader(runner=slow)(tmp_path / "v.mp4") is None
    bad = lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="non json")
    assert FfprobeReader(runner=bad)(tmp_path / "v.mp4") is None


def test_ffprobe_chiamato_senza_shell_con_lista_argomenti(tmp_path):
    seen = {}

    def runner(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return SimpleNamespace(returncode=0, stdout="{}")
    FfprobeReader(runner=runner)(tmp_path / "v; rm -rf.mp4")
    assert isinstance(seen["cmd"], list) and seen["cmd"][-1].endswith("v; rm -rf.mp4")
    assert not seen["kwargs"].get("shell")


# ---- nome file ----------------------------------------------------------------
def test_nome_file_pattern_noti(tmp_path):
    assert filename_date(tmp_path / "IMG_20230415_102030.jpg") == datetime(2023, 4, 15, 10, 20, 30)
    assert filename_date(tmp_path / "PXL_20221231_235959123.jpg") == datetime(2022, 12, 31, 23, 59, 59)
    assert filename_date(tmp_path / "VID-20230415-WA0001.mp4") == datetime(2023, 4, 15)
    assert filename_date(tmp_path / "Screenshot_20230415-101112.png") == datetime(2023, 4, 15, 10, 11, 12)
    assert filename_date(tmp_path / "2023-04-15 vacanza.jpg") == datetime(2023, 4, 15)


def test_nome_file_date_impossibili_scartate(tmp_path):
    assert filename_date(tmp_path / "IMG_20231315_000000.jpg") is None   # mese 13
    assert filename_date(tmp_path / "IMG_20230230.jpg") is None          # 30 febbraio
    assert filename_date(tmp_path / "foto_senza_data.jpg") is None


def test_nome_file_ora_non_valida_usa_mezzanotte(tmp_path):
    assert filename_date(tmp_path / "IMG_20230415_996999.jpg") == datetime(2023, 4, 15)


# ---- mtime e cascata -----------------------------------------------------------
def test_mtime_legge_ora_locale_e_none_se_manca(tmp_path):
    import os
    path = tmp_path / "a.bin"
    path.write_bytes(b"x")
    stamp = datetime(2018, 3, 4, 5, 6, 7)
    os.utime(path, (stamp.timestamp(), stamp.timestamp()))
    assert mtime_date(path) == stamp
    assert mtime_date(tmp_path / "manca") is None


def resolver(**steps):
    none = lambda p: None
    return DateResolver(exif=steps.get("exif", none), video=steps.get("video", none),
                        name=steps.get("name", none), mtime=steps.get("mtime", none))


def test_cascata_exif_ha_priorita_su_nome_e_mtime(tmp_path):
    r = resolver(exif=lambda p: datetime(2020, 1, 1), name=lambda p: datetime(2021, 2, 2),
                 mtime=lambda p: datetime(2022, 3, 3))
    assert r.resolve(tmp_path / "a.jpg") == (datetime(2020, 1, 1), DateSource.EXIF)


def test_cascata_foto_senza_exif_usa_nome_poi_mtime_poi_nessuna(tmp_path):
    path = tmp_path / "a.jpg"
    r = resolver(name=lambda p: datetime(2021, 2, 2), mtime=lambda p: datetime(2022, 3, 3))
    assert r.resolve(path) == (datetime(2021, 2, 2), DateSource.FILENAME)
    assert resolver(mtime=lambda p: datetime(2022, 3, 3)).resolve(path) == (datetime(2022, 3, 3), DateSource.MTIME)
    assert resolver().resolve(path) == (None, DateSource.NONE)


def test_cascata_video_usa_metadati_e_non_exif(tmp_path):
    r = resolver(exif=lambda p: datetime(1999, 1, 1), video=lambda p: datetime(2023, 4, 15, 1, 2, 3))
    assert r.resolve(tmp_path / "v.mp4") == (datetime(2023, 4, 15, 1, 2, 3), DateSource.VIDEO_META)


def test_cascata_scarta_date_fuori_intervallo(tmp_path):
    r = resolver(exif=lambda p: datetime(1970, 1, 1), mtime=lambda p: datetime(2023, 1, 1))
    assert r.resolve(tmp_path / "a.jpg") == (datetime(2023, 1, 1), DateSource.MTIME)


def test_resolver_segnala_ffprobe_mancante(tmp_path):
    def missing(cmd, **kwargs):
        raise FileNotFoundError
    r = DateResolver(exif=lambda p: None, video=FfprobeReader(runner=missing),
                     name=lambda p: None, mtime=lambda p: datetime(2023, 1, 1))
    assert r.resolve(tmp_path / "v.mp4") == (datetime(2023, 1, 1), DateSource.MTIME)
    assert r.ffprobe_missing is True


def test_file_senza_exif_non_stampa_avvisi(tmp_path, capsys):
    path = tmp_path / "finta.jpg"
    path.write_text("non sono un jpeg")
    assert exif_date(path) is None
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
