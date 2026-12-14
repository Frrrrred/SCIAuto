#!/bin/sh
# Private Apple Silicon macOS DMG builder (slim local-self-configuring edition).
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ "$(uname -s)/$(uname -m)" = Darwin/arm64 ] || { echo 'An Apple Silicon Mac is required.' >&2; exit 2; }
out=${1:?Specify a new private build directory}
[ ! -e "$out" ] || { echo 'Choose an unused build directory.' >&2; exit 2; }
(cd "$here" && shasum -a 256 -c SHA256SUMS)
for tool in git python3 hdiutil; do command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 2; }; done
python3 -c 'import sys; assert sys.version_info >= (3,11)'
umask 077
mkdir -p "$out"
out=$(cd "$out" && pwd)
git clone --branch codex/v1-product "$here/private-source.bundle" "$out/source"
root="$out/source"
set -- "$here"/*.whl
[ "$#" -eq 1 ]
python3 "$root/release/desktop/build_slim_runtime.py" \
  --identity "$here/release-identity.json" \
  --wheel "$1" \
  --wheel-lock "$here/wheel-lock.json" \
  --platform linux/arm64 \
  --out "$out/arm64"
if [ -n "${SCIAUTO_SIGNING_IDENTITY:-}" ]; then
  python3 "$root/release/desktop/package_unix.py" mac --runtime "$out/arm64" --out "$out/dist" --sign "$SCIAUTO_SIGNING_IDENTITY"
else
  python3 "$root/release/desktop/package_unix.py" mac --runtime "$out/arm64" --out "$out/dist"
fi
