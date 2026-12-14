#!/bin/sh
# Build a committed source snapshot, independent of the user's runtime data.
set +x
set -eu
case "${2:-}" in ""|--prepare-only) ;; *) echo 'Expected --prepare-only or no mode.' >&2; exit 2;; esac
[ "$#" -le 2 ] || exit 2
python3 -IBS - <<'PY'
import os
if any(key.startswith(("APPLE_", "SCIAUTO_SIGNING_", "SCIAUTO_NOTARY_", "SCIAUTO_REQUIRE_NOTARIZATION")) for key in os.environ):
    raise SystemExit("Do not expose Apple credentials to the preparation job.")
PY
cd "$(dirname "$0")/../.."
[ "$(uname -s)/$(uname -m)" = Darwin/arm64 ] || { echo 'An Apple Silicon Mac is required.' >&2; exit 2; }
out=${1:?Usage: sh release/desktop/mac_build.sh /new/build/directory}
[ ! -e "$out" ] || { echo 'Choose an unused build directory.' >&2; exit 2; }
for tool in git python3 hdiutil xcrun iconutil sips; do
  command -v "$tool" >/dev/null 2>&1 || { echo "Missing $tool" >&2; exit 2; }
done
git diff --quiet HEAD -- || { echo 'Commit changes before packaging.' >&2; exit 2; }
mkdir -p "$out"
out=$(cd "$out" && pwd)
commit=$(git rev-parse HEAD)
git archive --format=tar -o "$out/source.tar" HEAD
mkdir "$out/source"
tar -xf "$out/source.tar" -C "$out/source"
cd "$out/source"
python3 -I -B -m pip --disable-pip-version-check wheel --no-deps --wheel-dir "$out/wheels" .
shift
python3 -B -m release.desktop.mac_builder "$out" "$commit" "$@"
