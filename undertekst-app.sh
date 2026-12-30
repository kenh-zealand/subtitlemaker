#!/usr/bin/env bash
# Startes fra ikonet. Holder maskinen vågen, mens der arbejdes.
HER="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
VAAGEN=()
if command -v systemd-inhibit >/dev/null && systemd-inhibit --what=idle:sleep true 2>/dev/null; then
  VAAGEN=(systemd-inhibit --what=idle:sleep --who=Undertekst --why="Laver undertekster")
fi
"${VAAGEN[@]}" "$HER/undertekst.sh" --app "$@"
echo
read -rp "Tryk Enter for at lukke vinduet."
