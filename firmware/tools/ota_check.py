"""Firmware update test over USB (the same ota_* commands the page sends over Bluetooth).

    IRCAP_PORT=/dev/ttyACM1 python3 ota_check.py update  IMAGE.bin EXPECTED_FW     # send IMAGE, the board restarts into it
    IRCAP_PORT=/dev/ttyACM1 python3 ota_check.py updatez IMAGE.bin EXPECTED_FW     # the same, sent as raw deflate (4 KB window) that the board unpacks while receiving
    IRCAP_PORT=...          python3 ota_check.py updatebin IMAGE.bin EXPECTED_FW   # packed, through the binary receiver (ota_bin = what a write to the binary characteristic does), with a frame dropped on purpose
    IRCAP_PORT=...          python3 ota_check.py refusez IMAGE.bin                  # damaged / short / oversize packed streams are refused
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

import zlib
def pack(img):
    c = zlib.compressobj(9, zlib.DEFLATED, -12); return c.compress(img) + c.flush()

def send(c, img, finish=True, z=None, size=None):
    """Returns the reply of ota_end (or the failing reply). z: the packed bytes to send instead of img (img is then the unpacked image)."""
    data = z if z is not None else img
    r = c.call("ota_begin", size=size if size is not None else len(img), **({"z": len(data)} if z is not None else {}))
    if not r.get("ok"):
        return r
    off = 0
    while off < len(data):
        r = c.call("ota_chunk", o=off, d=base64.b64encode(data[off:off + CHUNK]).decode())
        if not r.get("ok"):
            return r
        off = r["next"]
    return c.call("ota_end") if finish else r

def send_bin(c, img, drop_at=None, frame=400, window=4000):
    """The binary path as the page does it: frames of [offset][bytes], a check with ota_pos after every window, resend from where the board is."""
    z = pack(img)
    r = c.call("ota_begin", size=len(img), z=len(z))
    if not r.get("ok"): return r, 0
    off, resent, dropped = 0, 0, False
    while off < len(z):
        end = min(len(z), off + window)
        for p in range(off, end, frame):
            if drop_at is not None and not dropped and p >= drop_at:
                dropped = True; continue                       # this frame never arrives
            c.call("ota_bin", o=p, d=base64.b64encode(z[p:min(p + frame, end)]).decode())
        for _ in range(30):
            r = c.call("ota_pos")
            if not r.get("ok"): return r, resent
            if r["next"] >= end: break
            time.sleep(0.1)
        if r["next"] < end: resent += 1
        off = r["next"]
    return c.call("ota_end"), resent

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
    if mode == "updatebin":
        want = sys.argv[3]
        t0 = time.time(); r, resent = send_bin(c, img, drop_at=len(pack(img)) // 3); print("  sent in %.1f s, %d resends" % (time.time() - t0, resent))
        check("the update is accepted", r.get("ok"), r)
        check("the dropped frame was noticed and resent", resent >= 1)
        c.close()
        time.sleep(30)
        c = reconnect(port)
        check(f"the board runs {want} after the restart", c.call("info").get("fw") == want)
        check("stored signals and rules are unchanged", snapshot(c) == before)
        c.close(); c = Capsule(port)
        check("still running it after a reset, so it was confirmed", c.call("info").get("fw") == want)
    elif mode in ("update", "updatez"):
        want = sys.argv[3]
        check("the board can unpack", mode == "update" or info.get("z") == 1)
        t0 = time.time(); r = send(c, img, z=pack(img) if mode == "updatez" else None); print("  sent in %.1f s" % (time.time() - t0))
        check("the update is accepted", r.get("ok"), r)
        c.close()
        time.sleep(30)   # do not touch the port before the new image has confirmed itself (20 s): opening it resets the board, and an unconfirmed image is then rolled back
        c = reconnect(port)
        i2 = c.call("info")
        check(f"the board runs {want} after the restart", i2.get("fw") == want, i2.get("fw"))
        check("stored signals and rules are unchanged", snapshot(c) == before)
        c.close(); c = Capsule(port)   # opening the port resets the board once more: it must come back on the same image (now confirmed)
        check("still running it after a reset, so it was confirmed", c.call("info").get("fw") == want)
    elif mode == "refusez":
        z = pack(img)
        bad = bytearray(z); bad[len(bad) // 2] ^= 0xFF
        r = send(c, img, z=bytes(bad)); check("a damaged packed stream is refused (during the transfer or at the end)", not r.get("ok"), r)
        c.call("ota_abort")
        r = send(c, img, z=z[: len(z) // 2]); check("a packed stream that stops early is refused at the end", not r.get("ok"), r)
        r = send(c, img, z=z, size=len(img) - 1000); check("a packed stream that unpacks to more than announced is refused", not r.get("ok"), r)
        r = send(c, img, z=z, size=len(img) + 1000); check("a packed stream that unpacks to less than announced is refused", not r.get("ok"), r)
        wrong = bytearray(img); wrong[12] = 9; r = send(c, bytes(wrong), z=pack(bytes(wrong))); check("a packed image for another chip is refused", not r.get("ok"), r)
        r = c.call("ota_begin", size=len(img), z=len(img) * 2); check("a packed size far above the image size is refused", not r.get("ok"), r)
        c.call("ota_abort")
        check("the board still runs the same firmware and data", c.call("info").get("fw") == info["fw"] and snapshot(c) == before)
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
