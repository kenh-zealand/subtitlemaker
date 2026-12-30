#!/usr/bin/env bash
# Lægger appen "Undertekst" i programmenuen.
set -euo pipefail
HER="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
MAPPE="$DATA/applications"
IKONER="$DATA/icons/hicolor/scalable/apps"
mkdir -p "$MAPPE" "$IKONER"
cp "$HER/ikon.svg" "$IKONER/dk.keha.Undertekst.svg"
rm -f "$MAPPE/undertekst.desktop"   # den gamle terminal-udgave
cat > "$MAPPE/dk.keha.Undertekst.desktop" <<SLUT
[Desktop Entry]
Type=Application
Name=Undertekst
Comment=Lav undertekster til videoer og hele mapper med Claude eller ChatGPT
Exec=/usr/bin/python3 "$HER/undertekst_app.py" %F
Icon=dk.keha.Undertekst
Terminal=false
StartupNotify=true
Categories=AudioVideo;Video;
MimeType=video/mp4;video/x-matroska;video/x-msvideo;video/quicktime;video/webm;video/mpeg;
Keywords=subtitles;srt;undertekster;oversæt;
SLUT
chmod +x "$HER/undertekst.sh" "$HER/undertekst_app.py"
update-desktop-database "$MAPPE" 2>/dev/null || true
gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true
python3 -c 'import gi; gi.require_version("Adw", "1")' 2>/dev/null || \
  echo "Mangler: libadwaita til Python. Kør:  sudo apt install python3-gi gir1.2-adw-1"
echo "Klar. Du finder 'Undertekst' i programmenuen. Resten sættes op inde i appen."
