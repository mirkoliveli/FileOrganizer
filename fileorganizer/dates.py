"""Determinazione della data di un file con la cascata della spec.

Ordine: 1) EXIF (foto), 2) metadati video via ffprobe, 3) data nel nome file,
4) mtime, 5) nessuna data. L'ora è quella scritta nel file, senza conversione di fuso.
Ogni passo è una funzione iniettabile in `DateResolver`, così i test non dipendono
da file reali, da ffprobe o dal filesystem.
"""

import json
import logging
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, NamedTuple, Optional, Tuple

import exifread

from .formats import is_photo, is_video
from .models import DateSource

# Limite inferiore accettato: scarta date vuote/epoca zero (1970). Il limite superiore è
# l'orologio (ora + tolleranza): nessuna fonte può dare una data nel futuro.
MIN_YEAR = 1971
FUTURE_TOLERANCE = timedelta(days=1)
# Le singole fonti scartano solo il non plausibile in assoluto; il resto (futuro,
# intervallo scelto dall'utente) lo decide `DateResolver`, che così può registrarlo.
SOURCE_MIN_YEAR = 1900

EXIF_TAGS = ("EXIF DateTimeOriginal", "EXIF DateTimeDigitized")

# Data (+ ora opzionale) nel nome: IMG_20230415_102030, PXL_20221231_235959123 (millisecondi
# ignorati), VID-20230415-WA0001, 2023-04-15...
FILENAME_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_ T]?([01]\d|2[0-3])[-_]?([0-5]\d)[-_]?([0-5]\d))?"
)

# exifread segnala con un avviso ogni file senza EXIF (normale: si passa al passo successivo).
logging.getLogger("exifread").setLevel(logging.CRITICAL)

DateFn = Callable[[Path], Optional[datetime]]


def is_valid_date(value: Optional[datetime], now: Optional[datetime] = None) -> bool:
    """True se la data è presente, dal 1971 in poi e non nel futuro (oltre `now` + 1 giorno)."""
    if value is None or value.year < MIN_YEAR:
        return False
    return value <= (now or datetime.now()) + FUTURE_TOLERANCE


def _parsed(value: Optional[datetime]) -> bool:
    """True se la fonte ha prodotto una data non assurda (il resto lo valuta il resolver)."""
    return value is not None and value.year >= SOURCE_MIN_YEAR


def parse_year_interval(min_text, max_text) -> Tuple[Optional[int], Optional[int]]:
    """Converte i due anni (testo, vuoto = nessun limite) in (min, max).

    Solleva `ValueError` con un messaggio chiaro se non sono interi (1..9999) o se min > max.
    """
    def one(label: str, text) -> Optional[int]:
        text = "" if text is None else str(text).strip()
        if not text:
            return None
        try:
            year = int(text)
        except ValueError:
            raise ValueError(f"{label} non valido: '{text}' non è un anno intero.") from None
        if not 1 <= year <= 9999:
            raise ValueError(f"{label} non valido: {year} è fuori da 1-9999.")
        return year

    low, high = one("Anno minimo", min_text), one("Anno massimo", max_text)
    if low is not None and high is not None and low > high:
        raise ValueError(f"Intervallo non valido: l'anno minimo ({low}) supera il massimo ({high}).")
    return low, high


def _parse_exif_value(text: str) -> Optional[datetime]:
    """Interpreta 'YYYY:MM:DD HH:MM:SS'; None se vuoto, a zeri o malformato."""
    try:
        return datetime.strptime(text.strip().rstrip("\x00")[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def exif_date(path: Path) -> Optional[datetime]:
    """Legge DateTimeOriginal, poi CreateDate (DateTimeDigitized) dall'EXIF.

    Qualsiasi errore di lettura equivale a "nessun dato" (si passa al passo successivo).
    """
    try:
        with open(path, "rb") as handle:
            tags = exifread.process_file(handle, details=False)
    except Exception:
        return None
    for name in EXIF_TAGS:
        if name in tags:
            parsed = _parse_exif_value(str(tags[name]))
            if _parsed(parsed):
                return parsed
    return None


def _parse_iso(text: str) -> Optional[datetime]:
    """Interpreta '2023-04-15T10:20:30...' tenendo l'ora scritta e ignorando fuso/frazioni."""
    try:
        return datetime.strptime(text.strip().replace(" ", "T")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


class FfprobeReader:
    """Callable `reader(path)` che legge `creation_time` di un video con ffprobe.

    Attributi:
        runner: funzione tipo `subprocess.run` (iniettabile nei test).
        binary: nome o percorso dell'eseguibile ffprobe.
        timeout: secondi massimi per file.
        missing: diventa True se ffprobe non è installato (per l'avviso nel piano).
    """

    def __init__(self, runner=subprocess.run, binary: str = "ffprobe", timeout: int = 15):
        self.runner = runner
        self.binary = binary
        self.timeout = timeout
        self.missing = False

    def _run(self, path: Path) -> Optional[dict]:
        """Esegue ffprobe (senza shell) e restituisce il JSON, o None se fallisce."""
        cmd = [self.binary, "-v", "quiet", "-print_format", "json", "-show_entries",
               "format_tags=creation_time:stream_tags=creation_time", str(path)]
        try:
            proc = self.runner(cmd, capture_output=True, text=True,
                               timeout=self.timeout, check=False)
        except FileNotFoundError:
            self.missing = True
            return None
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        try:
            return json.loads(proc.stdout)
        except (ValueError, TypeError):
            return None

    def __call__(self, path: Path) -> Optional[datetime]:
        """Prima il tag del container, poi quelli degli stream."""
        data = self._run(path)
        if not data:
            return None
        values = [(data.get("format") or {}).get("tags", {}).get("creation_time")]
        values += [(s.get("tags") or {}).get("creation_time") for s in data.get("streams", [])]
        for value in values:
            parsed = _parse_iso(value) if value else None
            if _parsed(parsed):
                return parsed
        return None


def filename_date(path: Path) -> Optional[datetime]:
    """Estrae la data (e l'ora, se presente) dal nome del file; solo date reali."""
    for match in FILENAME_RE.finditer(Path(path).name):
        year, month, day = (int(match.group(i)) for i in (1, 2, 3))
        hour, minute, second = (int(g) if g else 0 for g in match.groups()[3:])
        try:
            found = datetime(year, month, day, hour, minute, second)
        except ValueError:
            continue
        if _parsed(found):
            return found
    return None


def mtime_date(path: Path) -> Optional[datetime]:
    """Data di ultima modifica come ora locale; None se `stat` fallisce."""
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime)
    except (OSError, OverflowError, ValueError):
        return None


class Resolution(NamedTuple):
    """Esito della cascata: data, fonte e fonti scartate (in ordine di cascata)."""

    date: Optional[datetime]
    source: DateSource
    discarded: Tuple[DateSource, ...] = ()


class DateResolver:
    """Applica la cascata di determinazione della data a un file.

    Una data è scartata (e si passa alla fonte successiva) se è nel futuro (oltre
    `clock()` + 1 giorno) o fuori dall'intervallo di anni scelto dall'utente.

    Attributi (tutti sostituibili nei test):
        exif: funzione per le foto.
        video: funzione per i video (default: `FfprobeReader`).
        name: funzione sul nome file.
        mtime: funzione sull'mtime.
        min_year / max_year: intervallo di anni plausibili (None = nessun limite).
        clock: orologio iniettabile (default `datetime.now`).
    """

    def __init__(self, exif: DateFn = exif_date, video: Optional[DateFn] = None,
                 name: DateFn = filename_date, mtime: DateFn = mtime_date,
                 min_year: Optional[int] = None, max_year: Optional[int] = None,
                 clock: Callable[[], datetime] = datetime.now):
        self.exif = exif
        self.video = video if video is not None else FfprobeReader()
        self.name = name
        self.mtime = mtime
        self.min_year = min_year
        self.max_year = max_year
        self.clock = clock

    @property
    def has_interval(self) -> bool:
        """True se l'utente ha impostato almeno un limite sugli anni."""
        return self.min_year is not None or self.max_year is not None

    @property
    def ffprobe_missing(self) -> bool:
        """True se il lettore video ha rilevato che ffprobe non è installato."""
        return bool(getattr(self.video, "missing", False))

    def _rejection(self, value: datetime, limit: datetime) -> Optional[bool]:
        """None se la data è accettata; altrimenti True (da registrare) o False (scarto silenzioso)."""
        floor = self.min_year if self.min_year is not None else MIN_YEAR
        if value.year < floor:
            return self.min_year is not None  # sotto il 1971 senza intervallo: come prima
        if value > limit or (self.max_year is not None and value.year > self.max_year):
            return True
        return None

    def resolve_detailed(self, path: Path) -> Resolution:
        """Cascata completa: `Resolution(data, fonte, fonti scartate)`; (None, NONE) se nulla è valido."""
        steps = []
        if is_photo(path):
            steps.append((self.exif, DateSource.EXIF))
        elif is_video(path):
            steps.append((self.video, DateSource.VIDEO_META))
        steps += [(self.name, DateSource.FILENAME), (self.mtime, DateSource.MTIME)]
        limit = self.clock() + FUTURE_TOLERANCE
        discarded = []
        for func, source in steps:
            value = func(path)
            if value is None:
                continue
            verdict = self._rejection(value, limit)
            if verdict is None:
                return Resolution(value, source, tuple(discarded))
            if verdict:
                discarded.append(source)
        return Resolution(None, DateSource.NONE, tuple(discarded))

    def resolve(self, path: Path) -> Tuple[Optional[datetime], DateSource]:
        """Restituisce (data, fonte); (None, NONE) se nessun passo dà una data valida."""
        found = self.resolve_detailed(path)
        return found.date, found.source
