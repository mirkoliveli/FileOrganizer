"""Formati di file riconosciuti e funzioni di classificazione per estensione.

Il confronto delle estensioni è sempre case-insensitive; l'estensione originale del
file viene comunque preservata altrove (qui si decide solo "di che tipo è").
"""

from pathlib import Path

# Foto: JPG/JPEG, PNG, HEIC, GIF, WEBP, TIFF e RAW (CR2, NEF, ARW, DNG, GPR).
PHOTO_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".tif", ".tiff",
     ".cr2", ".nef", ".arw", ".dng", ".gpr"}
)

# Video: MP4, MOV, AVI, MKV, 3GP e LRV (proxy GoPro).
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".avi", ".mkv", ".3gp", ".lrv"})

# File sidecar che seguono il file principale con lo stesso nome base.
SIDECAR_EXTENSIONS = frozenset({".xmp", ".aae"})

# Estensione del video abbinabile a una foto (Live Photo).
LIVE_PHOTO_EXTENSION = ".mov"


def _ext(path) -> str:
    """Restituisce l'estensione in minuscolo (con il punto) di un percorso o nome."""
    return Path(path).suffix.lower()


def is_photo(path) -> bool:
    """True se l'estensione è un formato foto supportato."""
    return _ext(path) in PHOTO_EXTENSIONS


def is_video(path) -> bool:
    """True se l'estensione è un formato video supportato."""
    return _ext(path) in VIDEO_EXTENSIONS


def is_media(path) -> bool:
    """True se il file è una foto o un video supportato."""
    return is_photo(path) or is_video(path)


def is_sidecar(path) -> bool:
    """True se l'estensione è quella di un sidecar (.xmp, .aae)."""
    return _ext(path) in SIDECAR_EXTENSIONS
