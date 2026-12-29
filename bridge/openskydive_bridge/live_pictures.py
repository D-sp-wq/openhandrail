"""Image encoding for real-time model requests. No transport or desktop dependencies."""
import base64


def cheaper(b64: str, longest: int) -> str:
    """A picture at most ``longest`` pixels on its longer side, as JPEG; unchanged when ``longest`` is 0, Pillow is
    missing or the picture cannot be read. Points stay measured on the picture as the driver took it."""
    if longest <= 0:
        return b64
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        img.load()
        w, h = img.size
        if max(w, h) > longest:
            scale = longest / max(w, h)
            img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001 - the picture as given is still right
        return b64


# The realtime server closes the connection (code 1000, no error event) on a picture of about 256 KB base64 or more
# (measured 2026-12-21: 240 KB answered, 318 KB closed). A 1920x1080 window as PNG is often 1 MB.
PICTURE_B64_MAX = 200_000


def within_limit(b64: str) -> str:
    """The picture as given when it is small enough, else as JPEG: lower quality first, then smaller, until it fits.
    Points need no change: the model's points are on a 0-1000 grid of whatever picture it was given."""
    if len(b64) <= PICTURE_B64_MAX:
        return b64
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        img.load()
        img = img.convert("RGB")
        out = b64
        for _ in range(8):
            for quality in (80, 65, 50):
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=quality)
                out = base64.b64encode(buf.getvalue()).decode()
                if len(out) <= PICTURE_B64_MAX:
                    return out
            w, h = img.size
            img = img.resize((max(1, round(w * 0.75)), max(1, round(h * 0.75))), Image.LANCZOS)
        return out
    except Exception:  # noqa: BLE001 - the picture as given; the server may refuse it
        return b64
