"""Miniature per l'anteprima grafica dei duplicati (nessun import di Tkinter).

Immagini: Pillow in-process (per i JPEG `Image.draft()` fa ridurre il decoder con la
scala DCT, poi `thumbnail()` con resample veloce; orientamento EXIF applicato).
Video: ffmpeg, un solo fotogramma su pipe in PNG (runner iniettabile come per ffprobe).
ffmpeg non viene mai avviato per le immagini. Formati non decodificabili: segnaposto.
Il risultato è sempre PNG (bytes), leggibile da `tk.PhotoImage(data=...)` di Tk 8.6.
Le richieste sono sequenziali (nessun pool): lo script può girare su dischi meccanici.
"""
import io
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import NamedTuple, Optional

from PIL import Image, ImageDraw, ImageOps

from .formats import VIDEO_EXTENSIONS

MAX_SIZE = 320
CACHE_SIZE = 32
VIDEO_OFFSET_S = 1  # secondi dall'inizio: evita il primo fotogramma, spesso nero


class Thumb(NamedTuple):
    """Esito: PNG, risoluzione originale ("LxA" o ""), note e flag segnaposto."""

    png: bytes
    resolution: str
    note: str
    placeholder: bool
    ffmpeg_missing: bool = False


def _to_png(img: "Image.Image") -> bytes:
    """Serializza l'immagine in PNG."""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def placeholder_png(label: str, text: str, size: int = MAX_SIZE) -> bytes:
    """Segnaposto neutro con il tipo di file e un testo esplicativo."""
    img = Image.new("RGB", (size, size * 3 // 4), "#e9ecef")
    draw = ImageDraw.Draw(img)
    draw.text((10, 10), label, fill="#343a40")
    draw.text((10, 34), text, fill="#6c757d")
    return _to_png(img)


def _fallback(path: Path, text: str, missing: bool = False) -> Thumb:
    """Miniatura segnaposto per file non decodificabili."""
    kind = path.suffix.upper().lstrip(".") or "FILE"
    return Thumb(placeholder_png(kind, text), "", text, True, missing)


def image_thumbnail(path: Path, max_size: int = MAX_SIZE) -> Thumb:
    """Miniatura di un'immagine con Pillow; mai eccezioni (ripiega sul segnaposto)."""
    try:
        with Image.open(path) as img:
            w, h = img.size
            if img.getexif().get(274, 1) in (5, 6, 7, 8):
                w, h = h, w  # la risoluzione segue l'orientamento EXIF
            if img.format == "JPEG":
                img.draft("RGB", (max_size, max_size))  # riduzione DCT in decodifica
            img = ImageOps.exif_transpose(img)
            img.thumbnail((max_size, max_size), Image.Resampling.BILINEAR)
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGB")
            return Thumb(_to_png(img), f"{w} x {h}", "", False)
    except Exception:  # file corrotto, formato senza decoder (RAW, HEIC...), I/O
        return _fallback(path, "Anteprima non disponibile (formato non leggibile)")


def video_thumbnail(path: Path, runner=subprocess.run, binary: str = "ffmpeg",
                    max_size: int = MAX_SIZE, timeout: int = 20) -> Thumb:
    """Fotogramma di un video via ffmpeg (PNG su pipe, scalato); segnaposto se fallisce."""
    scale = f"scale='min({max_size},iw)':-2"
    cmd = [binary, "-v", "error", "-ss", str(VIDEO_OFFSET_S), "-i", str(path),
           "-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-vcodec", "png", "-"]
    try:
        proc = runner(cmd, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return _fallback(path, "ffmpeg non installato: niente anteprima video", True)
    except (OSError, subprocess.SubprocessError):
        return _fallback(path, "Anteprima video non disponibile")
    data = getattr(proc, "stdout", b"")
    if proc.returncode != 0 or not data:
        # video più corto di 1 s: nessun fotogramma dopo l'offset
        return _fallback(path, "Anteprima video non disponibile")
    return Thumb(data, "", "", False)


def make_thumbnail(path, runner=subprocess.run, max_size: int = MAX_SIZE) -> Thumb:
    """Sceglie il motore: ffmpeg solo per i video, Pillow per tutto il resto."""
    path = Path(path)
    if path.suffix.lower() in VIDEO_EXTENSIONS:
        return video_thumbnail(path, runner=runner, max_size=max_size)
    return image_thumbnail(path, max_size)


class ThumbnailCache:
    """Cache LRU in memoria delle miniature, con motore iniettabile (per i test)."""

    def __init__(self, maker=make_thumbnail, size: int = CACHE_SIZE):
        self._maker = maker
        self._size = size
        self._items: "OrderedDict[str, Thumb]" = OrderedDict()
        self._lock = threading.Lock()  # letta dalla GUI, scritta dal thread di lavoro

    def peek(self, path) -> Optional[Thumb]:
        """Miniatura già in cache (e la marca come recente), altrimenti None."""
        key = str(path)
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        return None

    def get(self, path) -> Thumb:
        """Dalla cache o generata (una sola volta finché resta in cache)."""
        thumb = self.peek(path)
        if thumb is None:
            thumb = self._maker(path)
            with self._lock:
                self._items[str(path)] = thumb
                while len(self._items) > self._size:
                    self._items.popitem(last=False)
        return thumb
