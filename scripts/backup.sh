#!/bin/sh
set -eu
cd /opt/forgejo
exec python3 -B scripts/backup.py backup
