#!/bin/sh
# Signing credentials belong only to this GitHub production step.
set +x
set -eu
umask 077
[ "$#" = 1 ] || { echo 'Expected the runner build directory.' >&2; exit 2; }
exec python3 -IBS release/desktop/mac_signing.py "$1"
