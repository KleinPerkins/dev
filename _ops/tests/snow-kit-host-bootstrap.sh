#!/usr/bin/env bash
set -euo pipefail

case "${BASH_SOURCE[0]}" in
  */*) fixture_dir="${BASH_SOURCE[0]%/*}" ;;
  *) fixture_dir=. ;;
esac
exec python3 -I -B "$fixture_dir/snow-kit-host-fixture.py"
