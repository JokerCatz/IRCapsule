#!/usr/bin/env bash
# Tests the firmware update card of web/index.html against the demo board in headless Chrome. Uses the image built in ~/.cache/ircapsule
# (build first: see docs/development.md) and a temporary site folder, so web/firmware/ is not touched.
set -e
root=$(cd "$(dirname "$0")/../.." && pwd)
bin=${IRCAP_BIN:-$HOME/.cache/ircapsule/build/ir_capsule.bin}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"; kill $srv 2>/dev/null || true' EXIT
mkdir -p "$tmp/firmware"; cp "$root/web/index.html" "$tmp/"; cp "$root/firmware/tools/ota_page_test.html" "$tmp/"; cp "$bin" "$tmp/firmware/ir_capsule-esp32c3.bin"
python3 - "$tmp" <<'P'
import hashlib, json, sys
d = sys.argv[1]; b = open(d + '/firmware/ir_capsule-esp32c3.bin', 'rb').read()
import zlib
c = zlib.compressobj(9, zlib.DEFLATED, -12); z = c.compress(b) + c.flush(); open(d + '/firmware/ir_capsule-esp32c3.bin.z', 'wb').write(z)
json.dump({"version": "99.0.0", "images": {"esp32c3": {"file": "ir_capsule-esp32c3.bin", "size": len(b), "sha256": hashlib.sha256(b).hexdigest(), "z": {"file": "ir_capsule-esp32c3.bin.z", "size": len(z), "sha256": hashlib.sha256(z).hexdigest()}}}}, open(d + '/firmware/latest.json', 'w'))
P
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
(cd "$tmp" && python3 -m http.server "$port" >/dev/null 2>&1) & srv=$!; sleep 1
google-chrome --headless=new --disable-gpu --no-sandbox --virtual-time-budget=300000 --dump-dom "http://localhost:$port/ota_page_test.html" 2>/dev/null | sed -n '/<pre id="out">/,/<\/pre>/p' | sed 's/<[^>]*>//g'
