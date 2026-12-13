#!/usr/bin/env python3
"""Decode the batch / ring buffers out of a saved /sys/class/drm/card0/error dump.

i915 writes buffers as zlib-compressed ascii85 (leading ':'), with each 32-bit word
byte-swapped. Usage:

    sudo cp /sys/class/drm/card0/error /tmp/err.txt
    python3 decode_i915_error.py /tmp/err.txt outdir
    # then e.g. print the dwords around ACTHD from outdir/batch.bin

Clear the stored error first with:  echo 1 | sudo tee /sys/class/drm/card0/error
(the kernel only keeps the first error until it is cleared).
"""
import base64
import re
import struct
import sys
import zlib


def blob(lines, title):
    for i, line in enumerate(lines):
        if line.startswith(title):
            data = []
            for m in lines[i + 1:]:
                if m.startswith(":") or (m and not re.match(r"^\S+ --- ", m)
                                         and not m.startswith(("available", "slice"))):
                    data.append(m)
                else:
                    break
            s = "".join(data)
            compressed = s.startswith(":")
            if compressed:
                s = s[1:]
            raw = base64.a85decode(s, adobe=False)
            raw = b"".join(raw[k:k + 4][::-1] for k in range(0, len(raw), 4))
            return zlib.decompress(raw) if compressed else raw
    return None


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    lines = open(sys.argv[1], errors="replace").read().split("\n")
    for engine in ("vcs0", "rcs0"):
        for what in ("batch", "ring"):
            b = blob(lines, "%s --- %s" % (engine, what))
            if b is None:
                continue
            path = "%s/%s-%s.bin" % (sys.argv[2], engine, what)
            open(path, "wb").write(b)
            print("%s: %d bytes" % (path, len(b)))
            if what == "batch":
                words = struct.unpack("<%dI" % (len(b) // 4), b)
                for off in range(0, min(len(words), 0x400 // 4) * 4, 4):
                    print("  %04x: %08x" % (off, words[off // 4]))


if __name__ == "__main__":
    main()
