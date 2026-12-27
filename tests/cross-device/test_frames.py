"""Synthetic framed bytes for the transport test. No desktop access."""
import struct
import sys
import time

if __name__ == "__main__":
    for i in range(120):
        body = b"\xff\xd8" + bytes([i]) * 100000 + b"\xff\xd9"
        sys.stdout.buffer.write(struct.pack("<III", 640, 480, len(body)) + body)
        sys.stdout.buffer.flush()
        time.sleep(.2)
