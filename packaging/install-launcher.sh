#!/usr/bin/env bash
# Installa il lanciatore di FileOrganizer nel menu delle applicazioni dell'utente.
# Uso: packaging/install-launcher.sh          (installa)
#      packaging/install-launcher.sh --remove (rimuove)
# Scrive solo in ~/.local/share/applications e ~/.local/share/icons (nessun sudo).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"
DESKTOP="$APPS/fileorganizer.desktop"

if [[ "${1:-}" == "--remove" ]]; then
    rm -f "$DESKTOP"
    for size in 256 128 64 48 32; do rm -f "$ICONS/${size}x${size}/apps/fileorganizer.png"; done
    command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
    echo "Lanciatore rimosso."
    exit 0
fi

PYTHON="$ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || { echo "Manca $PYTHON: creare prima il venv (vedi README)." >&2; exit 1; }

mkdir -p "$APPS"
for size in 256 128 64 48 32; do
    mkdir -p "$ICONS/${size}x${size}/apps"
    cp "$ROOT/fileorganizer/assets/icon_${size}.png" "$ICONS/${size}x${size}/apps/fileorganizer.png"
done

cat > "$DESKTOP" <<DESKTOP_ENTRY
[Desktop Entry]
Type=Application
Name=FileOrganizer
Comment=Ordina foto e video per data e gestisce i duplicati
Exec=$PYTHON -m fileorganizer
Path=$ROOT
Icon=fileorganizer
Terminal=false
Categories=Utility;Graphics;
StartupWMClass=tk
DESKTOP_ENTRY

command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$ICONS" 2>/dev/null || true
echo "Lanciatore installato: $DESKTOP"
