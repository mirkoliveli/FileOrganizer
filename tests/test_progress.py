"""Test di `PhaseTracker` e `ProgressEvent` (eventi di avanzamento a fasi)."""
from pathlib import Path

from fileorganizer.progress import PhaseTracker


class Clock:
    """Orologio finto controllabile."""
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_campi_indice_di_fase_e_tempo_trascorso():
    events, clock = [], Clock()
    tracker = PhaseTracker(events.append, 3, clock=clock)
    tracker.start("Date", total=2)
    clock.now += 2.5
    tracker.advance(1, Path("a.jpg"))
    tracker.start("Hash", total=4, bytes_total=100, done=1)
    first, second, third = events
    assert (first.phase, first.phase_index, first.phase_count, first.done, first.total) == ("Date", 1, 3, 0, 2)
    assert second.done == 1 and second.path == Path("a.jpg") and second.elapsed == 2.5
    assert (third.phase_index, third.done, third.bytes_total, third.elapsed) == (2, 1, 100, 0.0)


def test_add_bytes_e_limitato_nel_tempo_ma_advance_e_start_no():
    events, clock = [], Clock()
    tracker = PhaseTracker(events.append, 1, clock=clock, min_interval=0.1)
    tracker.start("Hash", total=2, bytes_total=10)
    tracker.add_bytes(1)          # subito dopo start: soppresso
    tracker.add_bytes(1)
    assert len(events) == 1
    clock.now += 0.2
    tracker.add_bytes(1)          # passato l'intervallo: emesso
    assert len(events) == 2 and events[-1].bytes_done == 3
    tracker.advance(1, bytes_done=5)   # per file: mai limitato
    tracker.advance(2, bytes_done=10)
    assert [e.done for e in events] == [0, 0, 1, 2]


def test_finish_emette_il_completamento_solo_se_manca():
    events = []
    tracker = PhaseTracker(events.append, 1)
    tracker.start("Confronto", total=3)
    tracker.finish()
    assert events[-1].done == 3 and len(events) == 2
    tracker.finish()                       # già completo: nessun evento in più
    assert len(events) == 2


def test_senza_callback_non_fa_nulla():
    tracker = PhaseTracker(None, 2)
    tracker.start("Hash", total=1)
    tracker.add_bytes(5)
    tracker.advance(1)
    tracker.finish()
