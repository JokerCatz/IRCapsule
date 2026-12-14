#!/usr/bin/env bash
# Release build: sets the firmware version, builds, and writes web/firmware/ir_capsule-esp32c3.bin + latest.json (what the config page
# downloads for "Download and update"), plus a whole-flash factory image in ~/.cache/ircapsule/release for blank boards.
#   firmware/tools/release.sh 0.3.0            prepare only
#   firmware/tools/release.sh 0.3.0 --publish  also commit, tag v0.3.0, push and create the GitHub release (update image + factory image)
# Needs ESP-IDF v6.1 (~/.espressif/v6.1). The build tree stays outside the repository.
set -e
ver=$1; [ -n "$ver" ] || { echo "usage: release.sh VERSION [--publish]"; exit 2; }
root=$(cd "$(dirname "$0")/../.." && pwd); cd "$root"
out=$HOME/.cache/ircapsule; mkdir -p "$out/release"
sed -i "s|^#define FW_VERSION \"[^\"]*\"|#define FW_VERSION \"$ver\"|" firmware/main/proto.c
echo "== building $ver"
bash -c '. "$HOME/.espressif/v6.1/esp-idf/export.sh" >/dev/null 2>&1; cd firmware && idf.py -B "$0/build" -D SDKCONFIG="$0/sdkconfig" build >/dev/null && python -m esptool --chip esp32c3 merge-bin -o "$0/release/ir_capsule-esp32c3-factory-'"$ver"'.bin" --flash-mode dio --flash-size 4MB --flash-freq 80m 0x0 "$0/build/bootloader/bootloader.bin" 0x8000 "$0/build/partition_table/partition-table.bin" 0x10a000 "$0/build/ota_data_initial.bin" 0x110000 "$0/build/ir_capsule.bin" >/dev/null' "$out"
mkdir -p web/firmware; rm -f web/firmware/*.bin web/firmware/*.z
cp "$out/build/ir_capsule.bin" web/firmware/ir_capsule-esp32c3.bin
python3 - "$ver" <<'P'
import datetime, hashlib, json, sys
b = open('web/firmware/ir_capsule-esp32c3.bin', 'rb').read()
import zlib
c = zlib.compressobj(9, zlib.DEFLATED, -12); z = c.compress(b) + c.flush()   # raw deflate, 4 KB window: what the capsule unpacks while receiving (ota.c)
d = zlib.decompressobj(-12); assert d.decompress(z) + d.flush() == b
open('web/firmware/ir_capsule-esp32c3.bin.z', 'wb').write(z)
json.dump({"version": sys.argv[1], "date": datetime.date.today().isoformat(), "images": {"esp32c3": {"file": "ir_capsule-esp32c3.bin", "size": len(b), "sha256": hashlib.sha256(b).hexdigest(),
  "z": {"file": "ir_capsule-esp32c3.bin.z", "size": len(z), "sha256": hashlib.sha256(z).hexdigest()}}}}, open('web/firmware/latest.json', 'w'), indent=1)
open('web/firmware/latest.json', 'a').write('\n')
P
bash firmware/tools/ota_page_test.sh | tail -3
if [ "$2" = "--publish" ]; then
  git add -A && git commit -m "Release $ver" && git tag "v$ver" && git push && git push --tags
  gh release create "v$ver" web/firmware/ir_capsule-esp32c3.bin "$out/release/ir_capsule-esp32c3-factory-$ver.bin" --title "IR Capsule $ver" \
    --notes "Firmware $ver (ESP32-C3). Update from the config page (Device tab, it offers this version by itself). ir_capsule-esp32c3.bin is the update image; ir_capsule-esp32c3-factory-$ver.bin is a whole flash image for a blank board (esptool write-flash 0x0 FILE). A board running an older firmware without update support needs the first update over USB: see the README."
fi
echo "== done: $ver"
