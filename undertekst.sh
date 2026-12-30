#!/usr/bin/env bash
# Starter værktøjet på Linux. Første gang oprettes et afgrænset Python-miljø.
set -euo pipefail
HER="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
if [ ! -f "$HER/.venv/klar" ] || [ "$HER/requirements.txt" -nt "$HER/.venv/klar" ]; then
  echo "Gør klar første gang ..."
  if [ ! -x "$HER/.venv/bin/python" ] && ! python3 -m venv "$HER/.venv"; then
    echo "Python-pakken venv mangler. Kør:  sudo apt install python3-venv"
    exit 1
  fi
  "$HER/.venv/bin/pip" install --quiet -r "$HER/requirements.txt"
  touch "$HER/.venv/klar"
fi
exec "$HER/.venv/bin/python" "$HER/undertekst.py" "$@"
