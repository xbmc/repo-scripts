"""QR codes as PNG files for Kodi to show, plus plain one-colour textures.
Standard library only: zlib + struct are all a grayscale PNG needs."""
import struct
import zlib

from lib.third_party.qrcodegen import QrCode


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def write_grayscale_png(path: str, rows) -> None:
    """rows: equally long byte strings, one byte (0 = black ... 255 = white) per pixel."""
    rows = list(rows)
    width, height = len(rows[0]), len(rows)
    raw = b"".join(b"\x00" + bytes(row) for row in rows)          # filter type 0 for every row
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)))
        f.write(_chunk(b"IDAT", zlib.compress(raw, 9)))
        f.write(_chunk(b"IEND", b""))


def write_qr_png(text: str, path: str, scale: int = 12, border: int = 4) -> int:
    """Writes a black-on-white QR code; returns its width in pixels. The quiet zone (border) is part
    of the image, so it scans on any skin background. Medium error correction: still reads when the
    TV glares a bit, but stays small enough to scan from the couch."""
    qr = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    size = qr.get_size() + 2 * border
    rows = []
    for y in range(size):
        line = bytes(0 if qr.get_module(x - border, y - border) else 255 for x in range(size))
        scaled = bytes(pixel for pixel in line for _ in range(scale))
        rows.extend([scaled] * scale)
    write_grayscale_png(path, rows)
    return size * scale


def write_solid_png(path: str, gray: int = 255, size: int = 8) -> None:
    """A plain square texture; Kodi tints it with colorDiffuse for backgrounds."""
    write_grayscale_png(path, [bytes([gray]) * size] * size)
