#!/usr/bin/env python3
"""Capture several QMP screendumps from a running QEMU VM.

Usage: qmp-capture.py QMP_SOCKET OUT_DIR COUNT INTERVAL_SECONDS [FORMAT]
FORMAT is ppm (default) or png (QEMU 7+).
"""
import json
import socket
import sys
import time
from pathlib import Path

qmp, out_dir, count, interval = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
image_format = sys.argv[5] if len(sys.argv) > 5 else "ppm"
out_dir.mkdir(parents=True, exist_ok=True)
s = socket.socket(socket.AF_UNIX)
s.connect(qmp)
f = s.makefile("rwb")
f.readline()
f.write(b'{"execute":"qmp_capabilities"}\n')
f.flush()
f.readline()
for index in range(count):
    target = out_dir / f"frame{index:03d}.{image_format}"
    arguments = {"filename": str(target)}
    if image_format != "ppm":
        arguments["format"] = image_format
    f.write(json.dumps({"execute": "screendump", "arguments": arguments}).encode() + b"\n")
    f.flush()
    reply = f.readline()
    if b"error" in reply:
        sys.exit(f"screendump failed: {reply.decode()}")
    time.sleep(interval)
s.close()
print(f"captured {count} frames into {out_dir}")
