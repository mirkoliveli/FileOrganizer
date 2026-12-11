"""Test della classificazione per estensione."""

import pytest

from fileorganizer.formats import is_media, is_photo, is_sidecar, is_video


@pytest.mark.parametrize("name", ["a.jpg", "A.JPEG", "a.Png", "a.HEIC", "a.gif", "a.webp",
                                  "a.tiff", "a.CR2", "a.nef", "a.arw", "a.dng", "a.gpr"])
def test_foto_riconosciute_senza_distinzione_maiuscole(name):
    assert is_photo(name) and is_media(name) and not is_video(name)


@pytest.mark.parametrize("name", ["a.mp4", "a.MOV", "a.avi", "a.mkv", "a.3gp", "a.LRV"])
def test_video_riconosciuti(name):
    assert is_video(name) and is_media(name) and not is_photo(name)


def test_sidecar_e_altri_file_non_sono_media():
    assert is_sidecar("a.XMP") and is_sidecar("a.aae")
    assert not is_media("a.xmp")
    assert not is_media("note.txt") and not is_media("senza_estensione")
