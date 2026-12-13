"""Test delle funzioni di formattazione dell'avanzamento (senza Tkinter)."""
from pathlib import Path

from fileorganizer.progress import ProgressEvent
from fileorganizer.viewmodel import (RateEstimator, format_count, format_eta, format_rate,
                                     format_size_pair, progress_fraction, status_text)

GB = 1024 ** 3
MB = 1024 ** 2


def test_format_count():
    assert format_count(7) == "7" and format_count(1240) == "1.240" and format_count(1234567) == "1.234.567"


def test_format_size_pair_nell_unita_del_totale():
    assert format_size_pair(int(3.2 * GB), int(8.8 * GB)) == "3,2 / 8,8 GB"
    assert format_size_pair(5 * MB, 20 * MB) == "5,0 / 20,0 MB"
    assert format_size_pair(10, 100) == "10 / 100 B"


def test_format_rate():
    assert format_rate(41 * MB) == "41 MB/s"
    assert format_rate(8.5 * MB) == "8,5 MB/s"
    assert format_rate(300 * 1024) == "300 KB/s"


def test_format_eta():
    assert format_eta(1) == "~5 s" and format_eta(47) == "~45 s"
    assert format_eta(61) == "~2 min" and format_eta(120) == "~2 min"
    assert format_eta(3900) == "~1 h 05 min"


def ev(**kw):
    base = dict(phase="Hash", phase_index=3, phase_count=4, done=1240, total=2100,
                bytes_done=int(3.2 * GB), bytes_total=int(8.8 * GB), elapsed=80.0)
    base.update(kw)
    return ProgressEvent(**base)


def test_status_text_fase_hash_con_stima():
    est = RateEstimator()
    est.update(ev(elapsed=0.0, bytes_done=0))
    est.update(ev(elapsed=60.0, bytes_done=int(2.4 * GB)))
    text = status_text(ev(), est)
    assert text.startswith("Hash 3/4: 1.240 / 2.100 file · 3,2 / 8,8 GB · ")
    assert "MB/s" in text and "~" in text


def test_status_text_hash_senza_dati_sufficienti_omette_velocita_e_stima():
    assert status_text(ev(elapsed=1.0), RateEstimator()) == "Hash 3/4: 1.240 / 2.100 file · 3,2 / 8,8 GB"


def test_status_text_altre_fasi_e_scansione_indeterminata():
    text = status_text(ProgressEvent("Date", 2, 4, 120, 4081, path=Path("/x/a.jpg")))
    assert text == "Date 2/4: 120 / 4.081 · /x/a.jpg"
    assert status_text(ProgressEvent("Scansione", 1, 4)) == "Scansione 1/4…"


def test_rate_estimator_none_prima_dei_dati_minimi_e_reset_a_cambio_fase():
    est = RateEstimator()
    assert est.update(ev(elapsed=0.0, bytes_done=0)) is None
    assert est.update(ev(elapsed=2.0, bytes_done=100 * MB)) is None          # < 5 s
    assert est.update(ev(elapsed=10.0, bytes_done=500 * MB)) is not None
    assert est.update(ev(phase_index=4, elapsed=0.0, bytes_done=0)) is None   # nuova fase: azzerato
    assert est.update(ev(phase_index=4, elapsed=6.0, bytes_done=60 * MB)) is None  # nessuna velocità ancora


def test_rate_estimator_smorza_i_picchi():
    est = RateEstimator()
    est.update(ev(elapsed=0.0, bytes_done=0, bytes_total=10 * GB))
    for second in range(1, 11):
        out = est.update(ev(elapsed=float(second), bytes_done=second * 40 * MB, bytes_total=10 * GB))
    steady = out[0]
    spike = est.update(ev(elapsed=11.0, bytes_done=10 * 40 * MB + 400 * MB, bytes_total=10 * GB))
    assert abs(steady - 40 * MB) < 1
    assert spike[0] < 0.3 * 400 * MB                      # un picco di 10x pesa solo il 20%


def test_progress_fraction():
    assert progress_fraction(ev(bytes_done=GB, bytes_total=4 * GB)) == 0.25
    assert progress_fraction(ProgressEvent("Date", 2, 4, 1, 4)) == 0.25
    assert progress_fraction(ProgressEvent("Scansione", 1, 4)) == 0.0
    assert progress_fraction(ev(bytes_done=2 * GB, bytes_total=GB)) == 1.0
