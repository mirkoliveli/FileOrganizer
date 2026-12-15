"""Test delle miniature (Pillow/ffmpeg iniettato) e dei helper dell'anteprima duplicati."""
import io
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from fileorganizer import thumbnails
from fileorganizer.models import (DateSource, EntryStatus, Plan, PlanEntry, DupAction)
from fileorganizer.thumbnails import ThumbnailCache, make_thumbnail
from fileorganizer.viewmodel import (action_sentence, duplicate_indices, file_info_lines,
                                     step_index)


def _open(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


def _no_runner(*_a, **_k):
    raise AssertionError("il runner non deve essere usato per le immagini")


def test_jpeg_draft_e_proporzioni(tmp_path):
    path = tmp_path / "a.jpg"
    Image.new("RGB", (2000, 1000), "red").save(path, "JPEG")
    thumb = make_thumbnail(path, runner=_no_runner)
    img = _open(thumb.png)
    assert max(img.size) <= 320 and not thumb.placeholder
    assert abs(img.size[0] / img.size[1] - 2.0) < 0.05
    assert thumb.resolution == "2000 x 1000"


def test_png_dimensioni(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGB", (100, 400), "blue").save(path)
    img = _open(make_thumbnail(path, runner=_no_runner).png)
    assert img.size == (80, 320)


def test_orientamento_exif(tmp_path):
    path = tmp_path / "o.jpg"
    exif = Image.Exif()
    exif[274] = 6  # ruota di 90°: 400x200 diventa 200x400
    Image.new("RGB", (400, 200), "green").save(path, "JPEG", exif=exif)
    thumb = make_thumbnail(path, runner=_no_runner)
    img = _open(thumb.png)
    assert img.size[1] > img.size[0]
    assert thumb.resolution == "200 x 400"


def test_file_corrotto_segnaposto(tmp_path):
    path = tmp_path / "rotto.jpg"
    path.write_bytes(b"non sono un'immagine")
    thumb = make_thumbnail(path, runner=_no_runner)
    assert thumb.placeholder and _open(thumb.png).size[0] > 0


def test_video_usa_il_runner(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "PNG")
    chiamate = []

    def runner(cmd, **_k):
        chiamate.append(cmd)
        return SimpleNamespace(returncode=0, stdout=buf.getvalue())

    thumb = make_thumbnail(tmp_path / "v.mp4", runner=runner)
    assert len(chiamate) == 1 and chiamate[0][0] == "ffmpeg"
    assert thumb.png == buf.getvalue() and not thumb.placeholder


def test_ffmpeg_mancante(tmp_path):
    def runner(*_a, **_k):
        raise FileNotFoundError

    thumb = make_thumbnail(tmp_path / "v.mov", runner=runner)
    assert thumb.placeholder and thumb.ffmpeg_missing


def test_cache_lru_non_decodifica_due_volte():
    conta = []

    def maker(path):
        conta.append(path)
        return thumbnails.Thumb(b"x", "", "", False)

    cache = ThumbnailCache(maker=maker, size=2)
    cache.get("a"); cache.get("a")
    assert conta == ["a"]
    cache.get("b"); cache.get("c")  # "a" esce dalla cache
    assert cache.peek("a") is None and cache.peek("c") is not None


def _plan():
    root = Path("/r")
    plan = Plan(source_root=root, dest_root=root)
    plan.entries.append(PlanEntry(root / "o.jpg", "main", 0, None, DateSource.NONE))
    for i, sospetta in enumerate((False, True, True), start=1):
        plan.entries.append(PlanEntry(root / f"c{i}.jpg", "main", i, None, DateSource.NONE,
                                      is_duplicate=True, duplicate_of=root / "o.jpg",
                                      suspicious=sospetta))
    plan.entries.append(PlanEntry(root / "c1.xmp", "sidecar", 1, None, DateSource.NONE))
    return plan


def test_navigazione_con_e_senza_filtro():
    plan = _plan()
    tutti = duplicate_indices(plan)
    assert tutti == [1, 2, 3]
    sospette = duplicate_indices(plan, only_suspicious=True)
    assert sospette == [2, 3]
    assert step_index(tutti, 1, 1) == 2 and step_index(tutti, 3, 1) is None
    assert step_index(tutti, 1, -1) is None
    assert step_index(sospette, 1, 1) == 2  # riga fuori filtro: riparte dal primo
    assert step_index([], 1, 1) is None


def test_testi_info_e_azione():
    righe = file_info_lines(Path("/r/sub/x.jpg"), 2048, "2020-01-01", "10 x 20", Path("/r"))
    assert righe[0] == "Percorso: sub" and righe[1] == "File: x.jpg"
    assert "2,0 KB" in righe[2] or "KB" in righe[2]
    assert righe[4].endswith("10 x 20")
    copia = PlanEntry(Path("/r/c.jpg"), "main", 1, None, DateSource.NONE,
                      is_duplicate=True, status=EntryStatus.DELETE)
    assert "ELIMINATA" in action_sentence(copia)
    copia.status = EntryStatus.SKIP_DUPLICATE
    assert "resta" in action_sentence(copia)
    copia.status = EntryStatus.MOVE
    copia.target = Path("/r/duplicati/c.jpg")
    assert "duplicati/c.jpg" in action_sentence(copia)
