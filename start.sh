#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
docker compose up -d --build
printf '%s\n' 'FerruleDesk is starting at http://127.0.0.1:29204/'
