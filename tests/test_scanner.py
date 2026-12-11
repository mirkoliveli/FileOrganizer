"""Test della scansione ricorsiva e delle esclusioni."""

from fileorganizer.scanner import scan, scan_dest_media

from .conftest import make_tree


def names(paths, root):
    return sorted(str(p.relative_to(root)) for p in paths)


def test_scansione_ricorsiva_trova_media_e_sidecar_ignora_altro(tree):
    make_tree(tree, {"a/IMG_1.JPG": "x", "a/b/v.mp4": "y", "a/IMG_1.xmp": "z",
                     "note.txt": "n", "a/b/c/" : ""})
    result = scan(tree)
    assert names(result.media, tree) == ["a/IMG_1.JPG", "a/b/v.mp4"]
    assert names(result.sidecars, tree) == ["a/IMG_1.xmp"]


def test_salta_log_e_cartelle_gestite_della_destinazione(tree):
    make_tree(tree, {"2023_04/2023_04_15.jpg": "1", "senza_data/x.jpg": "2",
                     "duplicati/d.jpg": "3", ".fileorganizer/f.jpg": "4",
                     "altro/2023_04/inner.jpg": "5", "nuova/n.jpg": "6"})
    result = scan(tree, tree)
    # `2023_04` annidato in "altro" non è una cartella gestita: va scansionato.
    assert names(result.media, tree) == ["altro/2023_04/inner.jpg", "nuova/n.jpg"]


def test_destinazione_separata_non_esclude_le_cartelle_dell_origine(tree, tmp_path):
    make_tree(tree, {"2023_04/a.jpg": "1"})
    assert names(scan(tree, tmp_path / "out").media, tree) == ["2023_04/a.jpg"]


def test_scan_dest_media_esclude_duplicati_e_percorsi_indicati(tree):
    make_tree(tree, {"2023_04/a.jpg": "1", "2023_04/b.jpg": "2", "senza_data/c.png": "3",
                     "duplicati/d.jpg": "4", "altro/e.jpg": "5"})
    found = scan_dest_media(tree, exclude={tree / "2023_04/b.jpg"})
    assert names(found, tree) == ["2023_04/a.jpg", "senza_data/c.png"]


def test_file_spazzatura_con_estensione_media_viene_ignorato(tree):
    make_tree(tree, {"a/._IMG_1.jpg": "j", "a/IMG_1.jpg": "x"})
    assert names(scan(tree).media, tree) == ["a/IMG_1.jpg"]
