#!/bin/sh
# Launcher installed as /app/bin/consistency inside the Flatpak.
export PYTHONPATH=/app/share/consistency
exec python3 -m consistency "$@"
