"""Firmware update test over USB (the same ota_* commands the page sends over Bluetooth).

    IRCAP_PORT=/dev/ttyACM1 python3 ota_check.py update  IMAGE.bin EXPECTED_FW     # send IMAGE, the board restarts into it
    IRCAP_PORT=...          python3 ota_check.py refuse  IMAGE.bin                  # wrong chip, damaged and short images are refused, the board keeps running
    IRCAP_PORT=...          python3 ota_check.py rollback CRASHING.bin OLD_FW       # an image that crashes at boot: the board comes back on OLD_FW

Stored signals / rules are listed before and after and must be identical. IMAGE is the app image (ir_capsule.bin), not the factory one."""
import base64, json, sys, time
sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")
from ircclient import Capsule

fails = 0
def check(name, cond, info=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ((" -- " + str(info)[:300]) if (info and not cond) else ""))
    fails += not cond

CHUNK = 1536

def send(c, img, finish=True):
    """Returns the reply of ota_end (or the failing reply)."""
    r = c.call("ota_begin", size=len(img))
    if not r.get("ok"):
        return r
    off = 0
    while off < len(img):
        r = c.call("ota_chunk", o=off, d=base64.b64encode(img[off:off + CHUNK]).decode())
        if not r.get("ok"):
            return r
        off = r["next"]
    return c.call("ota_end") if finish else r

def snapshot(c):
    L = c.call("list")
    return json.dumps({k: L.get(k) for k in ("dev", "sig", "rule")}, sort_keys=True)

def reconnect(port, wait=25.0):
    """The board restarts after an update; the USB device disappears and comes back."""
    time.sleep(2.0)
    end = time.time() + wait
    while time.time() < end:
        try:
            return Capsule(port, timeout=8.0)
        except Exception:
            time.sleep(1.0)
    raise SystemExit("board did not come back")

def main():
    mode, port = sys.argv[1], None
    import os
    port = os.environ.get("IRCAP_PORT")
    c = Capsule(port)
    info = c.call("info")
    print("board:", info.get("fw"), "chip", info.get("chip"), "slot", info.get("ota"))
    check("the firmware supports updates", bool(info.get("ota")) and info.get("chip") == "esp32c3")
    before = snapshot(c)
    img = open(sys.argv[2], "rb").read()
    if mode == "update":
        want = sys.argv[3]
        r = send(c, img)
        check("the update is accepted", r.get("ok"), r)
        c.close()
        time.sleep(30)   # do not touch the port before the new image has confirmed itself (20 s): opening it resets the board, and an unconfirmed image is then rolled back
        c = reconnect(port)
        i2 = c.call("info")
        check(f"the board runs {want} after the restart", i2.get("fw") == want, i2.get("fw"))
        check("stored signals and rules are unchanged", snapshot(c) == before)
        c.close(); c = Capsule(port)   # opening the port resets the board once more: it must come back on the same image (now confirmed)
        check("still running it after a reset, so it was confirmed", c.call("info").get("fw") == want)
    elif mode == "refuse":
        wrong = bytearray(img); wrong[12] = 9
        r = send(c, bytes(wrong)); check("an image for another chip (S3) is refused with the first block", not r.get("ok"), r)
        check("nothing is left running after a refusal", c.call("ota_abort").get("ok"))
        bad = bytearray(img); bad[len(bad) // 2] ^= 0xFF
        r = send(c, bytes(bad)); check("a damaged image (one byte flipped) is rejected at the end", not r.get("ok") and "reject" in str(r.get("err")), r)
        r = send(c, img[: len(img) // 2], finish=True); check("a short transfer is refused at the end", not r.get("ok"), r)
        r = c.call("ota_begin", size=0); check("size 0 is refused", not r.get("ok"), r)
        r = c.call("ota_begin", size=info["ota"] + 1); check("an image larger than the slot is refused", not r.get("ok"), r)
        c.call("ota_begin", size=len(img)); c.call("ota_chunk", o=0, d=base64.b64encode(img[:CHUNK]).decode())
        r = c.call("ota_chunk", o=5, d=base64.b64encode(img[:CHUNK]).decode()); check("a chunk at a wrong offset is not written and says where to continue", not r.get("ok") and r.get("next") == CHUNK, r)
        c.call("ota_abort")
        check("the board still runs the same firmware and data", c.call("info").get("fw") == info["fw"] and snapshot(c) == before)
    elif mode == "rollback":
        old = sys.argv[3]
        r = send(c, img); check("the (crashing) image is accepted: it is a valid image", r.get("ok"), r)
        c.close()
        time.sleep(3.0)
        c = reconnect(port, wait=60.0)   # crashes, resets, the bootloader notices the unconfirmed image and starts the old slot
        i2 = None
        for _ in range(10):
            try: i2 = c.call("info"); break
            except Exception: time.sleep(2.0)
        check(f"the board is back on {old} by itself", i2 is not None and i2.get("fw") == old, i2 and i2.get("fw"))
        check("stored signals and rules are unchanged", snapshot(c) == before)
    c.close()
    print("ALL PASS" if not fails else f"{fails} FAILED")
    sys.exit(1 if fails else 0)

main()
