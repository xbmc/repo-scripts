import gzip
import math
import os
import struct
import sys
import tempfile
import zlib
from array import array

try:
    import xbmcvfs
except ImportError:
    xbmcvfs = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    from PIL import Image
except ImportError:
    Image = None


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_BITPIX_TO_ARRAY = {
    8: "B",
    16: "h",
    32: "i",
    64: "q",
    -32: "f",
    -64: "d",
}
_BITPIX_TO_NP_DTYPE = {
    8: ">u1",
    16: ">i2",
    32: ">i4",
    64: ">i8",
    -32: ">f4",
    -64: ">f8",
}
_SQRT_LUT_SIZE = 4096
_SQRT_LUT = bytes(
    int(round(math.sqrt(i / float(_SQRT_LUT_SIZE - 1)) * 255.0))
    for i in range(_SQRT_LUT_SIZE)
)


class CancelledError(Exception):
    """Raised when an in-progress FITS render is cancelled."""


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError()


def _safe_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _acquire_local(path, temp_dir=None, cancel_event=None, progress_callback=None):
    """Return (local_path, should_delete). Never writes next to source.

    Networked (non-local) sources are copied in 256KB chunks so the operation
    stays interruptible instead of blocking on a single monolithic copy.
    """
    if os.path.isfile(path):
        return path, False

    if xbmcvfs is None:
        raise IOError("Cannot open non-local path without xbmcvfs: %s" % path)

    if temp_dir:
        os.makedirs(temp_dir, exist_ok=True)
    fd, local_tmp = tempfile.mkstemp(prefix="iv_fits_", suffix=".tmp", dir=temp_dir)
    os.close(fd)
    try:
        src = xbmcvfs.File(path, "r")
        try:
            total_size = 0
            if progress_callback is not None:
                try:
                    size_attr = getattr(src, "size", None)
                    if callable(size_attr):
                        total_size = int(size_attr() or 0)
                except Exception:
                    total_size = 0
            with open(local_tmp, "wb") as dst:
                chunk_size = 262144
                total_chunks = (total_size + chunk_size - 1) // chunk_size if total_size > 0 else 0
                chunks_received = 0
                last_pct = -1
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise CancelledError()
                    data = src.readBytes(chunk_size)
                    if not data:
                        break
                    dst.write(data)
                    chunks_received += 1
                    if progress_callback is not None and total_chunks > 0:
                        pct = min(100, (chunks_received * 100) // total_chunks)
                        if pct != last_pct:
                            last_pct = pct
                            _emit_progress(progress_callback, pct)
        finally:
            src.close()
        if os.path.getsize(local_tmp) == 0:
            raise IOError("xbmcvfs copy failed for %s" % path)
        return local_tmp, True
    except Exception:
        _safe_remove(local_tmp)
        raise


def _read_exact(stream, count):
    data = stream.read(count)
    if len(data) != count:
        raise ValueError("Unexpected end of FITS file")
    return data


_MAX_FITS_NAXIS = 999
_MAX_HEADER_BLOCKS = 2048  # ~5.9 MB (~73,728 header cards)


def _skip_bytes(stream, count, cancel_event=None):
    remaining = count
    chunk_size = 524288
    while remaining > 0:
        _check_cancel(cancel_event)
        to_read = chunk_size if remaining > chunk_size else remaining
        data = stream.read(to_read)
        if not data:
            raise ValueError("Unexpected end of FITS file")
        remaining -= len(data)


_BAYER_PATTERNS = {"RGGB", "BGGR", "GRBG", "GBRG"}


def _get_bayer_pattern(header):
    for key in ("BAYERPAT", "COLORTYP"):
        val = header.get(key)
        if val is None:
            continue
        pat = str(val).strip().upper()
        if pat in _BAYER_PATTERNS:
            return pat
    return None


def _is_top_down(header):
    order = header.get("ROWORDER")
    if order is None:
        return False
    return str(order).strip().upper().replace("_", "-") == "TOP-DOWN"


def _header_int(header, key, default=0):
    value = header.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("Invalid integer FITS keyword %s: %r" % (key, value))
    return int(value)


def _find_image_hdu(stream, cancel_event=None, seekable=True):
    stream.seek(0)
    while True:
        _check_cancel(cancel_event)
        header = _read_header(stream, cancel_event=cancel_event)
        if header is None:
            raise ValueError("No image HDU found")
        naxis = _header_int(header, "NAXIS", 0)
        bitpix = _header_int(header, "BITPIX", 8)
        if naxis >= 2:
            # Allow primary HDUs (no XTENSION) and IMAGE extensions; skip
            # TABLE, BINTABLE, and any other non-image extension types.
            is_image_hdu = (
                "XTENSION" not in header
                or str(header.get("XTENSION") or "").strip().upper() == "IMAGE"
            )
            if is_image_hdu:
                width = _header_int(header, "NAXIS1", 0)
                height = _header_int(header, "NAXIS2", 0)
                depth = _header_int(header, "NAXIS3", 1) if naxis >= 3 else 1
                if width <= 0 or height <= 0:
                    raise ValueError("Invalid FITS image dimensions: %dx%d" % (width, height))
                data_offset = stream.tell()
                return header, data_offset, width, height, depth, bitpix
        skip = _hdu_size(header)
        if skip < 0:
            raise ValueError("Invalid FITS header")
        if seekable:
            stream.seek(stream.tell() + skip)
        else:
            _skip_bytes(stream, skip, cancel_event=cancel_event)


def _parse_value(text):
    text = text.strip()
    if not text:
        return None
    if text.startswith("'"):
        chars = []
        index = 1
        while index < len(text):
            char = text[index]
            if char == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    chars.append("'")
                    index += 2
                    continue
                index += 1
                break
            chars.append(char)
            index += 1
        return "".join(chars)
    value = text.split("/", 1)[0].strip()
    if value.upper() in ("T", "F"):
        return value.upper() == "T"
    try:
        if any(char in value for char in ".eEDd"):
            return float(value.replace("D", "E").replace("d", "e"))
        return int(value)
    except ValueError:
        return value


def _read_header(stream, cancel_event=None):
    cards = []
    blocks = 0
    while True:
        _check_cancel(cancel_event)
        block = stream.read(2880)
        if not block:
            if blocks == 0:
                return None
            raise ValueError("Unexpected end of FITS file")
        if len(block) != 2880:
            raise ValueError("Unexpected end of FITS file")
        blocks += 1
        if blocks > _MAX_HEADER_BLOCKS:
            raise ValueError("FITS header exceeds maximum size")
        block_cards = [
            block[index:index + 80].decode("ascii", "replace")
            for index in range(0, 2880, 80)
        ]
        cards.extend(block_cards)
        if any(card[:8].strip() == "END" for card in block_cards):
            break

    header = {}
    for card in cards:
        keyword = card[:8].strip()
        if keyword == "END":
            break
        if card[8:10] == "= ":
            header[keyword] = _parse_value(card[10:])
    return header


def _hdu_size(header):
    bitpix = _header_int(header, "BITPIX", 8)
    naxis = _header_int(header, "NAXIS", 0)
    if naxis < 0 or naxis > _MAX_FITS_NAXIS:
        raise ValueError("Invalid FITS NAXIS: %d" % naxis)
    if bitpix == 0 or abs(bitpix) % 8 != 0:
        raise ValueError("Invalid FITS BITPIX: %d" % bitpix)

    pcount = _header_int(header, "PCOUNT", 0)
    gcount = _header_int(header, "GCOUNT", 1)
    if pcount < 0 or gcount < 0:
        raise ValueError("Invalid FITS PCOUNT/GCOUNT: %d/%d" % (pcount, gcount))

    if naxis == 0:
        if "XTENSION" not in header:
            return 0
        size = (abs(bitpix) // 8) * gcount * pcount
        return (size + 2879) // 2880 * 2880

    pixel_count = 1
    has_zero = False
    for index in range(1, naxis + 1):
        dim = _header_int(header, "NAXIS%d" % index, 0)
        if dim < 0:
            raise ValueError("Invalid FITS NAXIS%d: %d" % (index, dim))
        if dim == 0:
            has_zero = True
            pixel_count = 0
        elif not has_zero:
            pixel_count *= dim

    size = (abs(bitpix) // 8) * gcount * (pcount + pixel_count)
    return (size + 2879) // 2880 * 2880


def _header_float(header, key, default):
    value = header.get(key, default)
    return default if value is None else float(value)


def _normalize_target_box(max_dimension):
    if max_dimension is None:
        return None
    if isinstance(max_dimension, (tuple, list)):
        w, h = int(max_dimension[0]), int(max_dimension[1])
        return (w, h) if w > 0 and h > 0 else None
    dim = int(max_dimension)
    return (dim, dim) if dim > 0 else None


def _target_size(width, height, max_dimension):
    box = _normalize_target_box(max_dimension)
    if box is None:
        return width, height
    max_w, max_h = box
    if width <= max_w and height <= max_h:
        return width, height
    ratio = min(max_w / float(width), max_h / float(height))
    return max(1, int(round(width * ratio))), max(1, int(round(height * ratio)))


def _emit_progress(progress_callback, pct):
    if progress_callback is None:
        return
    try:
        progress_callback(pct)
    except Exception:
        pass


def _sample_row_bytes(raw_row, itemsize, col_offsets, dst_buf, dst_pos):
    if itemsize == 1:
        for i, off in enumerate(col_offsets):
            dst_buf[dst_pos + i] = raw_row[off]
        return dst_pos + len(col_offsets)
    if itemsize == 2:
        for off in col_offsets:
            dst_buf[dst_pos] = raw_row[off]
            dst_buf[dst_pos + 1] = raw_row[off + 1]
            dst_pos += 2
        return dst_pos
    if itemsize == 4:
        for off in col_offsets:
            dst_buf[dst_pos:dst_pos + 4] = raw_row[off:off + 4]
            dst_pos += 4
        return dst_pos
    for off in col_offsets:
        dst_buf[dst_pos:dst_pos + itemsize] = raw_row[off:off + itemsize]
        dst_pos += itemsize
    return dst_pos


def _read_downscaled_pixels(
    stream,
    data_offset,
    width,
    height,
    bitpix,
    out_width,
    out_height,
    seekable,
    top_down=False,
    cancel_event=None,
):
    """Read and downsample a FITS plane into top-to-bottom display order."""
    array_type = _BITPIX_TO_ARRAY.get(bitpix)
    if array_type is None:
        raise ValueError("Unsupported BITPIX %d" % bitpix)

    itemsize = array(array_type).itemsize
    row_bytes = width * itemsize
    out_row_bytes = out_width * itemsize
    scale_x = out_width != width
    col_offsets = (
        [int(ox * width / out_width) * itemsize for ox in range(out_width)]
        if scale_x
        else None
    )

    if top_down:
        src_y_for_display = [int(oy * height / out_height) for oy in range(out_height)]
    else:
        # Display row 0 corresponds to FITS row (height - 1).
        src_y_for_display = [
            height - 1 - int(oy * height / out_height) for oy in range(out_height)
        ]

    packed = bytearray(out_height * out_row_bytes)

    if seekable:
        if out_height == height and out_width == width:
            # Contiguous read path: avoids one seek/read syscall per row.
            stream.seek(data_offset)
            if top_down:
                chunk_rows = 256
                for oy0 in range(0, height, chunk_rows):
                    _check_cancel(cancel_event)
                    n_rows = min(chunk_rows, height - oy0)
                    raw = _read_exact(stream, n_rows * row_bytes)
                    dst_pos = oy0 * out_row_bytes
                    packed[dst_pos:dst_pos + len(raw)] = raw
            else:
                chunk_rows = 256
                for src_y0 in range(0, height, chunk_rows):
                    _check_cancel(cancel_event)
                    n_rows = min(chunk_rows, height - src_y0)
                    raw = _read_exact(stream, n_rows * row_bytes)
                    for i in range(n_rows):
                        oy = height - 1 - (src_y0 + i)
                        dst_pos = oy * out_row_bytes
                        src_pos = i * row_bytes
                        packed[dst_pos:dst_pos + row_bytes] = raw[src_pos:src_pos + row_bytes]
        else:
            for oy, src_y in enumerate(src_y_for_display):
                if oy % 64 == 0:
                    _check_cancel(cancel_event)
                stream.seek(data_offset + src_y * row_bytes)
                raw_row = _read_exact(stream, row_bytes)
                dst_pos = oy * out_row_bytes
                if scale_x:
                    _sample_row_bytes(raw_row, itemsize, col_offsets, packed, dst_pos)
                else:
                    packed[dst_pos:dst_pos + row_bytes] = raw_row
    else:
        # Gzipped FITS is forward-only: read bottom-to-top, place flipped.
        needed = {}
        for oy, src_y in enumerate(src_y_for_display):
            needed.setdefault(src_y, []).append(oy)
        max_src_y = max(needed)
        stream.seek(data_offset)
        for src_y in range(max_src_y + 1):
            if src_y % 64 == 0:
                _check_cancel(cancel_event)
            target_oys = needed.get(src_y)
            if target_oys is None:
                _skip_bytes(stream, row_bytes, cancel_event=cancel_event)
                continue
            raw_row = _read_exact(stream, row_bytes)
            first_oy = target_oys[0]
            first_pos = first_oy * out_row_bytes
            if scale_x:
                _sample_row_bytes(raw_row, itemsize, col_offsets, packed, first_pos)
            else:
                packed[first_pos:first_pos + row_bytes] = raw_row
            for extra_oy in target_oys[1:]:
                extra_pos = extra_oy * out_row_bytes
                packed[extra_pos:extra_pos + out_row_bytes] = (
                    packed[first_pos:first_pos + out_row_bytes]
                )

    data = array(array_type)
    data.frombytes(packed)
    del packed
    if itemsize > 1 and sys.byteorder != "big":
        data.byteswap()
    return data


def _read_downscaled_rgb_planes(
    stream,
    data_offset,
    width,
    height,
    bitpix,
    out_width,
    out_height,
    seekable,
    top_down=False,
    cancel_event=None,
):
    """Read and downsample a 3-plane RGB FITS cube (NAXIS3 == 3)."""
    array_type = _BITPIX_TO_ARRAY.get(bitpix)
    if array_type is None:
        raise ValueError("Unsupported BITPIX %d" % bitpix)

    itemsize = array(array_type).itemsize
    plane_bytes = width * height * itemsize

    if seekable:
        planes = []
        for channel in range(3):
            planes.append(
                _read_downscaled_pixels(
                    stream,
                    data_offset + channel * plane_bytes,
                    width,
                    height,
                    bitpix,
                    out_width,
                    out_height,
                    seekable=True,
                    top_down=top_down,
                    cancel_event=cancel_event,
                )
            )
        return planes[0], planes[1], planes[2]

    # Gzipped RGB cube: read planes sequentially in one forward pass.
    row_bytes = width * itemsize
    out_row_bytes = out_width * itemsize
    scale_x = out_width != width
    col_offsets = (
        [int(ox * width / out_width) * itemsize for ox in range(out_width)]
        if scale_x
        else None
    )
    if top_down:
        src_y_for_display = [int(oy * height / out_height) for oy in range(out_height)]
    else:
        src_y_for_display = [
            height - 1 - int(oy * height / out_height) for oy in range(out_height)
        ]
    needed = {}
    for oy, src_y in enumerate(src_y_for_display):
        needed.setdefault(src_y, []).append(oy)

    max_src_y = max(needed)
    stream.seek(data_offset)
    planes = []
    for channel in range(3):
        packed = bytearray(out_height * out_row_bytes)
        limit_y = (max_src_y + 1) if channel == 2 else height
        for src_y in range(limit_y):
            if src_y % 64 == 0:
                _check_cancel(cancel_event)
            target_oys = needed.get(src_y)
            if target_oys is None:
                _skip_bytes(stream, row_bytes, cancel_event=cancel_event)
                continue
            raw_row = _read_exact(stream, row_bytes)
            first_pos = target_oys[0] * out_row_bytes
            if scale_x:
                _sample_row_bytes(raw_row, itemsize, col_offsets, packed, first_pos)
            else:
                packed[first_pos:first_pos + row_bytes] = raw_row
            for extra_oy in target_oys[1:]:
                extra_pos = extra_oy * out_row_bytes
                packed[extra_pos:extra_pos + out_row_bytes] = (
                    packed[first_pos:first_pos + out_row_bytes]
                )
        arr = array(array_type)
        arr.frombytes(packed)
        del packed
        if itemsize > 1 and sys.byteorder != "big":
            arr.byteswap()
        planes.append(arr)
    return planes[0], planes[1], planes[2]


def _bayer_channel_positions(pattern, x_offset=0, y_offset=0):
    """Map R, G1, G2, B to (dy, dx) inside each 2x2 display super-pixel."""
    # Apply optional XBAYROFF/YBAYROFF shifts.
    y0 = y_offset & 1
    x0 = x_offset & 1
    grid = (
        (pattern[y0 * 2 + x0], pattern[y0 * 2 + (x0 ^ 1)]),
        (pattern[(y0 ^ 1) * 2 + x0], pattern[(y0 ^ 1) * 2 + (x0 ^ 1)]),
    )
    r_pos = b_pos = None
    g_positions = []
    for dy in (0, 1):
        for dx in (0, 1):
            ch = grid[dy][dx]
            if ch == "R":
                r_pos = (dy, dx)
            elif ch == "B":
                b_pos = (dy, dx)
            else:
                g_positions.append((dy, dx))
    return r_pos, g_positions[0], g_positions[1], b_pos


def _decode_bayer_pair(
    top_row,
    bot_row,
    bx_list,
    r_pos,
    g1_pos,
    g2_pos,
    b_pos,
    is_float,
    r_out,
    g_out,
    b_out,
    out_base,
):
    rows = (top_row, bot_row)
    r_row = rows[r_pos[0]]
    r_dx = r_pos[1]
    g1_row = rows[g1_pos[0]]
    g1_dx = g1_pos[1]
    g2_row = rows[g2_pos[0]]
    g2_dx = g2_pos[1]
    b_row = rows[b_pos[0]]
    b_dx = b_pos[1]

    if is_float:
        for ox, bx in enumerate(bx_list):
            x0 = bx * 2
            idx = out_base + ox
            r_out[idx] = r_row[x0 + r_dx]
            b_out[idx] = b_row[x0 + b_dx]
            g1 = g1_row[x0 + g1_dx]
            g2 = g2_row[x0 + g2_dx]
            g1_ok = math.isfinite(g1)
            g2_ok = math.isfinite(g2)
            if g1_ok and g2_ok:
                g_out[idx] = (g1 + g2) * 0.5
            elif g1_ok:
                g_out[idx] = g1
            else:
                g_out[idx] = g2
    else:
        for ox, bx in enumerate(bx_list):
            x0 = bx * 2
            idx = out_base + ox
            r_out[idx] = r_row[x0 + r_dx]
            g_out[idx] = (g1_row[x0 + g1_dx] + g2_row[x0 + g2_dx]) >> 1
            b_out[idx] = b_row[x0 + b_dx]


def _raw_row_to_array(raw_row, array_type, itemsize):
    arr = array(array_type)
    arr.frombytes(raw_row)
    if itemsize > 1 and sys.byteorder != "big":
        arr.byteswap()
    return arr


def _read_debayered_superpixels(
    stream,
    data_offset,
    width,
    height,
    bitpix,
    out_width,
    out_height,
    pattern,
    x_offset,
    y_offset,
    bayer_top_down,
    seekable,
    cancel_event=None,
):
    """Super-pixel debayer a 2D Bayer FITS into bottom-up display (R, G, B) arrays."""
    array_type = _BITPIX_TO_ARRAY.get(bitpix)
    if array_type is None:
        raise ValueError("Unsupported BITPIX %d" % bitpix)

    itemsize = array(array_type).itemsize
    row_bytes = width * itemsize
    blocks_w = width // 2
    blocks_h = height // 2
    is_float = bitpix < 0

    bx_list = (
        list(range(out_width))
        if out_width == blocks_w
        else [int(ox * blocks_w / out_width) for ox in range(out_width)]
    )
    by_list = (
        list(range(out_height))
        if out_height == blocks_h
        else [int(oy * blocks_h / out_height) for oy in range(out_height)]
    )

    r_pos, g1_pos, g2_pos, b_pos = _bayer_channel_positions(pattern, x_offset, y_offset)
    pixel_count = out_width * out_height
    r_out = array(array_type, [0]) * pixel_count
    g_out = array(array_type, [0]) * pixel_count
    b_out = array(array_type, [0]) * pixel_count

    if seekable:
        for oy, by in enumerate(by_list):
            if oy % 32 == 0:
                _check_cancel(cancel_event)
            # Adjacent rows are contiguous on disk; read both in one seek+read.
            if bayer_top_down:
                # Index Bayer pattern in file order, then place flipped for bottom-up display.
                first_y = by * 2
                stream.seek(data_offset + first_y * row_bytes)
                pair_raw = _read_exact(stream, row_bytes * 2)
                top_arr = _raw_row_to_array(pair_raw[:row_bytes], array_type, itemsize)
                bot_arr = _raw_row_to_array(pair_raw[row_bytes:], array_type, itemsize)
                out_oy = out_height - 1 - oy
            else:
                src_top = height - 1 - by * 2
                src_bot = src_top - 1
                stream.seek(data_offset + src_bot * row_bytes)
                pair_raw = _read_exact(stream, row_bytes * 2)
                bot_arr = _raw_row_to_array(pair_raw[:row_bytes], array_type, itemsize)
                top_arr = _raw_row_to_array(pair_raw[row_bytes:], array_type, itemsize)
                out_oy = oy
            _decode_bayer_pair(
                top_arr,
                bot_arr,
                bx_list,
                r_pos,
                g1_pos,
                g2_pos,
                b_pos,
                is_float,
                r_out,
                g_out,
                b_out,
                out_oy * out_width,
            )
    else:
        # Gzipped Bayer FITS: stream sequentially and pair rows as they arrive.
        needed_pairs = {}
        for oy, by in enumerate(by_list):
            if bayer_top_down:
                src_top = by * 2
                src_bot = src_top + 1
                first_y, second_y = src_top, src_bot
                out_oy = out_height - 1 - oy
            else:
                src_top = height - 1 - by * 2
                src_bot = src_top - 1
                first_y, second_y = src_bot, src_top
                out_oy = oy
            needed_pairs.setdefault(first_y, []).append((out_oy, second_y, bayer_top_down))

        needed_rows = set()
        for entries in needed_pairs.values():
            for _, second_y, _ in entries:
                needed_rows.add(second_y)

        max_y = max(max(needed_pairs), max(needed_rows))
        pending_rows = {}
        stream.seek(data_offset)
        for src_y in range(max_y + 1):
            if src_y % 64 == 0:
                _check_cancel(cancel_event)
            is_first = src_y in needed_pairs
            is_second = src_y in needed_rows
            if not is_first and not is_second:
                _skip_bytes(stream, row_bytes, cancel_event=cancel_event)
                continue
            row_arr = _raw_row_to_array(_read_exact(stream, row_bytes), array_type, itemsize)
            if is_first:
                for oy, second_y, is_top in needed_pairs[src_y]:
                    pending_rows[second_y] = (oy, row_arr, is_top)
            if is_second and src_y in pending_rows:
                oy, other_arr, is_top = pending_rows.pop(src_y)
                top_arr, bot_arr = (other_arr, row_arr) if is_top else (row_arr, other_arr)
                _decode_bayer_pair(
                    top_arr,
                    bot_arr,
                    bx_list,
                    r_pos,
                    g1_pos,
                    g2_pos,
                    b_pos,
                    is_float,
                    r_out,
                    g_out,
                    b_out,
                    oy * out_width,
                )

    return r_out, g_out, b_out


def _display_range_raw(
    data,
    is_float,
    bins=1024,
    low_percentile=0.01,
    high_percentile=0.99,
    max_samples=100000,
):
    """Compute (low, high) display stretch limits in raw pixel units."""
    count = len(data)
    if count == 0:
        return 0.0, 1.0

    stride = max(1, count // max_samples)
    samples = data[::stride] if stride > 1 else data

    if is_float:
        finite = [v for v in samples if math.isfinite(v)]
        if not finite:
            return 0.0, 1.0
        vmin = min(finite)
        vmax = max(finite)
        values = finite
    else:
        vmin = min(samples)
        vmax = max(samples)
        values = samples

    if vmin == vmax:
        return float(vmin), float(vmax) + 1.0

    span = float(vmax - vmin)
    inv_span = (bins - 1) / span
    counts = [0] * bins
    for value in values:
        index = int((value - vmin) * inv_span)
        if index < 0:
            index = 0
        elif index >= bins:
            index = bins - 1
        counts[index] += 1

    total = len(values)

    def percentile(probability):
        target = total * probability
        cumulative = 0
        for index, bucket in enumerate(counts):
            cumulative += bucket
            if cumulative >= target:
                return vmin + (index + 0.5) / bins * span
        return float(vmax)

    low = percentile(low_percentile)
    high = percentile(high_percentile)
    if high <= low:
        low, high = float(vmin), float(vmax)
    return float(low), float(high)


def _build_int_lut(min_val, max_val, raw_low, raw_high, invert):
    """Precompute an exact 0..255 sqrt-stretch LUT for 8-bit or 16-bit FITS."""
    span = raw_high - raw_low
    if span <= 0.0:
        return bytes(max_val - min_val + 1)
    inv_span = (_SQRT_LUT_SIZE - 1) / span
    lut_max = _SQRT_LUT_SIZE - 1
    out = bytearray(max_val - min_val + 1)
    if invert:
        for idx, value in enumerate(range(min_val, max_val + 1)):
            pos = int((raw_high - value) * inv_span)
            if pos <= 0:
                out[idx] = 0
            elif pos >= lut_max:
                out[idx] = 255
            else:
                out[idx] = _SQRT_LUT[pos]
    else:
        for idx, value in enumerate(range(min_val, max_val + 1)):
            pos = int((value - raw_low) * inv_span)
            if pos <= 0:
                out[idx] = 0
            elif pos >= lut_max:
                out[idx] = 255
            else:
                out[idx] = _SQRT_LUT[pos]
    return bytes(out)


def _write_chunk(stream, kind, data):
    stream.write(struct.pack(">I", len(data)))
    stream.write(kind)
    stream.write(data)
    crc = zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF
    stream.write(struct.pack(">I", crc))


def _map_channel_row(
    data,
    base,
    width,
    int_lut,
    lut_offset,
    is_float,
    invert,
    raw_low,
    raw_high,
    inv_span,
    row_buf,
    start,
    stride,
):
    lut_max = _SQRT_LUT_SIZE - 1
    sqrt_lut = _SQRT_LUT
    if int_lut is not None:
        if lut_offset == 0:
            pos = start
            for x in range(width):
                row_buf[pos] = int_lut[data[base + x]]
                pos += stride
        else:
            pos = start
            for x in range(width):
                row_buf[pos] = int_lut[data[base + x] + lut_offset]
                pos += stride
    elif is_float:
        pos = start
        if invert:
            for x in range(width):
                val = data[base + x]
                if not math.isfinite(val):
                    row_buf[pos] = 0
                else:
                    idx = int((raw_high - val) * inv_span)
                    row_buf[pos] = 0 if idx <= 0 else (255 if idx >= lut_max else sqrt_lut[idx])
                pos += stride
        else:
            for x in range(width):
                val = data[base + x]
                if not math.isfinite(val):
                    row_buf[pos] = 0
                else:
                    idx = int((val - raw_low) * inv_span)
                    row_buf[pos] = 0 if idx <= 0 else (255 if idx >= lut_max else sqrt_lut[idx])
                pos += stride
    else:
        pos = start
        if invert:
            for x in range(width):
                idx = int((raw_high - data[base + x]) * inv_span)
                row_buf[pos] = 0 if idx <= 0 else (255 if idx >= lut_max else sqrt_lut[idx])
                pos += stride
        else:
            for x in range(width):
                idx = int((data[base + x] - raw_low) * inv_span)
                row_buf[pos] = 0 if idx <= 0 else (255 if idx >= lut_max else sqrt_lut[idx])
                pos += stride


def _make_channel_params(bitpix, bscale, raw_low, raw_high):
    invert = bscale < 0.0
    int_lut = None
    lut_offset = 0
    if bitpix == 8:
        int_lut = _build_int_lut(0, 255, raw_low, raw_high, invert)
    elif bitpix == 16:
        int_lut = _build_int_lut(-32768, 32767, raw_low, raw_high, invert)
        lut_offset = 32768
    span = raw_high - raw_low
    inv_span = ((_SQRT_LUT_SIZE - 1) / span) if span > 0.0 else 0.0
    return int_lut, lut_offset, invert, raw_low, raw_high, inv_span


def _stretch_channel_to_bytes(data, width, height, bitpix, params, cancel_event=None):
    """Stretch an array channel into an 8-bit bytes buffer (uses C fast paths)."""
    int_lut, lut_offset, invert, raw_low, raw_high, inv_span = params
    is_float = bitpix < 0
    if int_lut is not None:
        if bitpix == 8:
            return data.tobytes().translate(int_lut)
        # Rotate the 65536-byte LUT so signed int16 negative indices map directly.
        signed_lut = int_lut[lut_offset:] + int_lut[:lut_offset]
        out = bytearray(width * height)
        lut_get = signed_lut.__getitem__
        for y in range(height):
            if y % 64 == 0:
                _check_cancel(cancel_event)
            base = y * width
            out[base:base + width] = bytes(map(lut_get, data[base:base + width]))
        return bytes(out)

    out = bytearray(width * height)
    for y in range(height):
        if y % 64 == 0:
            _check_cancel(cancel_event)
        base = y * width
        _map_channel_row(
            data, base, width, None, 0, is_float, invert,
            raw_low, raw_high, inv_span, out, base, 1,
        )
    return bytes(out)


def _save_pillow_bytes(output_path, width, height, mode, raw_bytes, output_format):
    img = Image.frombytes(mode, (width, height), raw_bytes)
    if output_format == "jpeg":
        img.save(output_path, format="JPEG", quality=92, optimize=False)
    else:
        img.save(output_path, format="PNG", compress_level=1)


def _resolve_output_format(output_path, output_format):
    if output_format:
        fmt = output_format.lower()
        return "jpeg" if fmt in ("jpg", "jpeg") else "png"
    ext = os.path.splitext(output_path)[1].lower()
    if ext in (".jpg", ".jpeg"):
        return "jpeg"
    return "png"


def _write_grayscale_output(
    output_path,
    width,
    height,
    data,
    bitpix,
    bscale,
    raw_low,
    raw_high,
    output_format="png",
    cancel_event=None,
):
    if Image is not None:
        params = _make_channel_params(bitpix, bscale, raw_low, raw_high)
        gray = _stretch_channel_to_bytes(data, width, height, bitpix, params, cancel_event)
        _save_pillow_bytes(output_path, width, height, "L", gray, output_format)
        return
    with open(output_path, "wb") as out_stream:
        _write_grayscale_png(
            out_stream, width, height, data, bitpix, bscale, raw_low, raw_high,
            cancel_event=cancel_event,
        )


def _write_rgb_output(
    output_path,
    width,
    height,
    r_data,
    g_data,
    b_data,
    bitpix,
    bscale,
    ranges,
    output_format="png",
    cancel_event=None,
):
    if Image is not None:
        r_low, r_high = ranges[0]
        g_low, g_high = ranges[1]
        b_low, b_high = ranges[2]
        r_params = _make_channel_params(bitpix, bscale, r_low, r_high)
        g_params = r_params if (g_low, g_high) == (r_low, r_high) else _make_channel_params(bitpix, bscale, g_low, g_high)
        b_params = r_params if (b_low, b_high) == (r_low, r_high) else (g_params if (b_low, b_high) == (g_low, g_high) else _make_channel_params(bitpix, bscale, b_low, b_high))
        r_bytes = _stretch_channel_to_bytes(r_data, width, height, bitpix, r_params, cancel_event)
        g_bytes = _stretch_channel_to_bytes(g_data, width, height, bitpix, g_params, cancel_event)
        b_bytes = _stretch_channel_to_bytes(b_data, width, height, bitpix, b_params, cancel_event)
        img = Image.merge(
            "RGB",
            (
                Image.frombytes("L", (width, height), r_bytes),
                Image.frombytes("L", (width, height), g_bytes),
                Image.frombytes("L", (width, height), b_bytes),
            ),
        )
        if output_format == "jpeg":
            img.save(output_path, format="JPEG", quality=92, optimize=False)
        else:
            img.save(output_path, format="PNG", compress_level=1)
        return
    with open(output_path, "wb") as out_stream:
        _write_rgb_png(
            out_stream, width, height, r_data, g_data, b_data, bitpix, bscale, ranges,
            cancel_event=cancel_event,
        )


def _display_range_np(arr, is_float, bins=1024, low_percentile=0.01, high_percentile=0.99, max_samples=200000):
    flat = arr.ravel()
    count = flat.size
    if count == 0:
        return 0.0, 1.0
    stride = max(1, count // max_samples)
    samples = flat[::stride]
    if is_float:
        samples = samples[np.isfinite(samples)]
        if samples.size == 0:
            return 0.0, 1.0
    samples_f = samples.astype(np.float64, copy=False)
    vmin = float(samples_f.min())
    vmax = float(samples_f.max())
    if vmin == vmax:
        return vmin, vmax + 1.0
    low, high = np.percentile(samples_f, [low_percentile * 100.0, high_percentile * 100.0])
    low = float(low)
    high = float(high)
    if high <= low:
        return vmin, vmax
    return low, high


def _stretch_np_to_u8(arr, bitpix, bscale, raw_low, raw_high):
    invert = bscale < 0.0
    span = raw_high - raw_low
    if span <= 0.0:
        return np.zeros(arr.shape, dtype=np.uint8)
    if bitpix in (8, 16):
        min_v, max_v = (0, 255) if bitpix == 8 else (-32768, 32767)
        lut = np.frombuffer(_build_int_lut(min_v, max_v, raw_low, raw_high, invert), dtype=np.uint8)
        if bitpix == 8:
            return lut[arr]
        return lut[arr.astype(np.int32) + 32768]

    is_float = bitpix < 0
    vals = arr.astype(np.float32, copy=True)
    if is_float:
        finite = np.isfinite(vals)
        norm = np.zeros(vals.shape, dtype=np.float32)
        if invert:
            norm[finite] = (np.float32(raw_high) - vals[finite]) * np.float32(1.0 / span)
        else:
            norm[finite] = (vals[finite] - np.float32(raw_low)) * np.float32(1.0 / span)
    else:
        if invert:
            norm = (np.float32(raw_high) - vals) * np.float32(1.0 / span)
        else:
            norm = (vals - np.float32(raw_low)) * np.float32(1.0 / span)
    np.clip(norm, 0.0, 1.0, out=norm)
    np.sqrt(norm, out=norm)
    return np.rint(norm * np.float32(255.0)).astype(np.uint8)


def _bin_or_sample_np(plane, out_w, out_h, top_down, is_float):
    """Box-bin by integer factor when shrinking >=2x, then sample to exact size."""
    h, w = plane.shape
    if not top_down:
        plane = plane[::-1]
    by = max(1, h // out_h)
    bx = max(1, w // out_w)
    if by >= 2 and bx >= 2:
        # Use a clean integer box-average factor to preserve stars and SNR.
        crop_h = (h // by) * by
        crop_w = (w // bx) * bx
        cropped = plane[:crop_h, :crop_w].reshape(crop_h // by, by, crop_w // bx, bx)
        if is_float:
            with np.errstate(all="ignore"):
                plane = np.nanmean(cropped.astype(np.float32, copy=False), axis=(1, 3))
        else:
            plane = cropped.mean(axis=(1, 3), dtype=np.float32).astype(plane.dtype, copy=False)
        h, w = plane.shape
    if h == out_h and w == out_w:
        return np.ascontiguousarray(plane)
    ys = (np.arange(out_h, dtype=np.int64) * h) // out_h
    xs = (np.arange(out_w, dtype=np.int64) * w) // out_w
    return np.ascontiguousarray(plane[ys][:, xs])


def _write_u8_array(output_path, u8_arr, output_format):
    if u8_arr.ndim == 2:
        h, w = u8_arr.shape
        if Image is not None:
            _save_pillow_bytes(output_path, w, h, "L", u8_arr.tobytes(), output_format)
            return
        with open(output_path, "wb") as stream:
            _write_raw_u8_png(stream, w, h, u8_arr.tobytes(), color_type=0)
    else:
        h, w, _ = u8_arr.shape
        if Image is not None:
            _save_pillow_bytes(output_path, w, h, "RGB", u8_arr.tobytes(), output_format)
            return
        with open(output_path, "wb") as stream:
            _write_raw_u8_png(stream, w, h, u8_arr.tobytes(), color_type=2)


def _write_raw_u8_png(stream, width, height, pixels, color_type):
    channels = 1 if color_type == 0 else 3
    stride = width * channels
    stream.write(PNG_SIGNATURE)
    _write_chunk(stream, b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
    compressor = zlib.compressobj(1)
    view = memoryview(pixels)
    row_buf = bytearray(1 + stride)
    row_buf[0] = 0
    for y in range(height):
        start = y * stride
        row_buf[1:] = view[start:start + stride]
        compressed = compressor.compress(row_buf)
        if compressed:
            _write_chunk(stream, b"IDAT", compressed)
    compressed = compressor.flush()
    if compressed:
        _write_chunk(stream, b"IDAT", compressed)
    _write_chunk(stream, b"IEND", b"")


def _render_fits_memmap_numpy(local_path, output_path, max_dimension, output_format, cancel_event, progress_callback):
    with open(local_path, "rb") as stream:
        header, data_offset, width, height, depth, bitpix = _find_image_hdu(
            stream, cancel_event=cancel_event, seekable=True
        )
    dtype_str = _BITPIX_TO_NP_DTYPE.get(bitpix)
    if dtype_str is None:
        raise ValueError("Unsupported BITPIX %d" % bitpix)
    _emit_progress(progress_callback, 20)
    _check_cancel(cancel_event)

    is_float = bitpix < 0
    bscale = _header_float(header, "BSCALE", 1.0)
    # Standard FITS display puts row 0 at the bottom (matching Siril, DS9, fv),
    # even when ROWORDER='TOP-DOWN' is carried over from capture metadata.
    bayer_top_down = _is_top_down(header)

    if depth == 3:
        out_w, out_h = _target_size(width, height, max_dimension)
        cube = np.memmap(local_path, dtype=dtype_str, mode="r", offset=data_offset, shape=(3, height, width))
        try:
            r_p = _bin_or_sample_np(cube[0], out_w, out_h, False, is_float)
            _check_cancel(cancel_event)
            g_p = _bin_or_sample_np(cube[1], out_w, out_h, False, is_float)
            _check_cancel(cancel_event)
            b_p = _bin_or_sample_np(cube[2], out_w, out_h, False, is_float)
        finally:
            del cube
        _check_cancel(cancel_event)
        rl, rh = _display_range_np(r_p, is_float)
        gl, gh = _display_range_np(g_p, is_float)
        bl, bh = _display_range_np(b_p, is_float)
        low = min(rl, gl, bl)
        high = max(rh, gh, bh)
        if high <= low:
            high = low + 1.0
        rgb = np.empty((out_h, out_w, 3), dtype=np.uint8)
        rgb[:, :, 0] = _stretch_np_to_u8(r_p, bitpix, bscale, low, high)
        rgb[:, :, 1] = _stretch_np_to_u8(g_p, bitpix, bscale, low, high)
        rgb[:, :, 2] = _stretch_np_to_u8(b_p, bitpix, bscale, low, high)
        _write_u8_array(output_path, rgb, output_format)
        _emit_progress(progress_callback, 100)
        return output_path

    bayer_pattern = _get_bayer_pattern(header)
    if bayer_pattern is not None and width >= 2 and height >= 2:
        blocks_w = width // 2
        blocks_h = height // 2
        out_w, out_h = _target_size(blocks_w, blocks_h, max_dimension)
        x_offset = int(header.get("XBAYROFF", 0) or 0)
        y_offset = int(header.get("YBAYROFF", 0) or 0)
        r_pos, g1_pos, g2_pos, b_pos = _bayer_channel_positions(bayer_pattern, x_offset, y_offset)
        raw = np.memmap(local_path, dtype=dtype_str, mode="r", offset=data_offset, shape=(height, width))
        try:
            # Honor ROWORDER when indexing the 2x2 Bayer pattern, then ensure bottom-up display.
            if bayer_top_down:
                plane = raw
                out_top_down = False
            else:
                plane = raw[::-1]
                out_top_down = True
            # Extract 2x2 super-pixel sub-planes directly in C/NumPy.
            even_h = blocks_h * 2
            even_w = blocks_w * 2
            p_r = plane[r_pos[0]:even_h:2, r_pos[1]:even_w:2]
            p_g1 = plane[g1_pos[0]:even_h:2, g1_pos[1]:even_w:2]
            p_g2 = plane[g2_pos[0]:even_h:2, g2_pos[1]:even_w:2]
            p_b = plane[b_pos[0]:even_h:2, b_pos[1]:even_w:2]
            r_p = _bin_or_sample_np(p_r, out_w, out_h, out_top_down, is_float)
            _check_cancel(cancel_event)
            b_p = _bin_or_sample_np(p_b, out_w, out_h, out_top_down, is_float)
            _check_cancel(cancel_event)
            g1_p = _bin_or_sample_np(p_g1, out_w, out_h, out_top_down, is_float)
            g2_p = _bin_or_sample_np(p_g2, out_w, out_h, out_top_down, is_float)
        finally:
            del raw
        if is_float:
            g1_f = g1_p.astype(np.float32, copy=False)
            g2_f = g2_p.astype(np.float32, copy=False)
            g1_ok = np.isfinite(g1_f)
            g2_ok = np.isfinite(g2_f)
            g_p = np.where(g1_ok & g2_ok, (g1_f + g2_f) * 0.5, np.where(g1_ok, g1_f, g2_f))
        else:
            g_p = ((g1_p.astype(np.int64) + g2_p.astype(np.int64)) >> 1).astype(g1_p.dtype, copy=False)
        _check_cancel(cancel_event)
        rl, rh = _display_range_np(r_p, is_float)
        gl, gh = _display_range_np(g_p, is_float)
        bl, bh = _display_range_np(b_p, is_float)
        rgb = np.empty((out_h, out_w, 3), dtype=np.uint8)
        rgb[:, :, 0] = _stretch_np_to_u8(r_p, bitpix, bscale, rl, rh)
        rgb[:, :, 1] = _stretch_np_to_u8(g_p, bitpix, bscale, gl, gh)
        rgb[:, :, 2] = _stretch_np_to_u8(b_p, bitpix, bscale, bl, bh)
        _write_u8_array(output_path, rgb, output_format)
        _emit_progress(progress_callback, 100)
        return output_path

    out_w, out_h = _target_size(width, height, max_dimension)
    raw = np.memmap(local_path, dtype=dtype_str, mode="r", offset=data_offset, shape=(height, width))
    try:
        plane = _bin_or_sample_np(raw, out_w, out_h, False, is_float)
    finally:
        del raw
    _check_cancel(cancel_event)
    low, high = _display_range_np(plane, is_float)
    gray = _stretch_np_to_u8(plane, bitpix, bscale, low, high)
    _write_u8_array(output_path, gray, output_format)
    _emit_progress(progress_callback, 100)
    return output_path


def _write_grayscale_png(
    stream,
    width,
    height,
    data,
    bitpix,
    bscale,
    raw_low,
    raw_high,
    cancel_event=None,
):
    stream.write(PNG_SIGNATURE)
    _write_chunk(
        stream,
        b"IHDR",
        struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0),
    )

    is_float = bitpix < 0
    int_lut, lut_offset, invert, low, high, inv_span = _make_channel_params(
        bitpix, bscale, raw_low, raw_high
    )
    compressor = zlib.compressobj(1)
    row_buf = bytearray(1 + width)
    row_buf[0] = 0

    for y in range(height):
        if y % 64 == 0:
            _check_cancel(cancel_event)
        _map_channel_row(
            data,
            y * width,
            width,
            int_lut,
            lut_offset,
            is_float,
            invert,
            low,
            high,
            inv_span,
            row_buf,
            1,
            1,
        )
        compressed = compressor.compress(row_buf)
        if compressed:
            _write_chunk(stream, b"IDAT", compressed)

    compressed = compressor.flush()
    if compressed:
        _write_chunk(stream, b"IDAT", compressed)
    _write_chunk(stream, b"IEND", b"")


def _write_rgb_png(
    stream,
    width,
    height,
    r_data,
    g_data,
    b_data,
    bitpix,
    bscale,
    ranges,
    cancel_event=None,
):
    stream.write(PNG_SIGNATURE)
    _write_chunk(
        stream,
        b"IHDR",
        struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
    )

    is_float = bitpix < 0
    r_low, r_high = ranges[0]
    g_low, g_high = ranges[1]
    b_low, b_high = ranges[2]

    r_params = _make_channel_params(bitpix, bscale, r_low, r_high)
    if (g_low, g_high) == (r_low, r_high):
        g_params = r_params
    else:
        g_params = _make_channel_params(bitpix, bscale, g_low, g_high)
    if (b_low, b_high) == (r_low, r_high):
        b_params = r_params
    elif (b_low, b_high) == (g_low, g_high):
        b_params = g_params
    else:
        b_params = _make_channel_params(bitpix, bscale, b_low, b_high)

    compressor = zlib.compressobj(1)
    row_buf = bytearray(1 + width * 3)
    row_buf[0] = 0

    for y in range(height):
        if y % 64 == 0:
            _check_cancel(cancel_event)
        base = y * width
        _map_channel_row(r_data, base, width, r_params[0], r_params[1], is_float, r_params[2], r_params[3], r_params[4], r_params[5], row_buf, 1, 3)
        _map_channel_row(g_data, base, width, g_params[0], g_params[1], is_float, g_params[2], g_params[3], g_params[4], g_params[5], row_buf, 2, 3)
        _map_channel_row(b_data, base, width, b_params[0], b_params[1], is_float, b_params[2], b_params[3], b_params[4], b_params[5], row_buf, 3, 3)
        compressed = compressor.compress(row_buf)
        if compressed:
            _write_chunk(stream, b"IDAT", compressed)

    compressed = compressor.flush()
    if compressed:
        _write_chunk(stream, b"IDAT", compressed)
    _write_chunk(stream, b"IEND", b"")


def _combined_range(r_data, g_data, b_data, is_float):
    r_low, r_high = _display_range_raw(r_data, is_float=is_float)
    g_low, g_high = _display_range_raw(g_data, is_float=is_float)
    b_low, b_high = _display_range_raw(b_data, is_float=is_float)
    low = min(r_low, g_low, b_low)
    high = max(r_high, g_high, b_high)
    if high <= low:
        high = low + 1.0
    return (low, high), (low, high), (low, high)


def _render_from_stream(
    stream,
    output_path,
    max_dimension,
    seekable,
    cancel_event,
    progress_callback=None,
    output_format="png",
):
    header, data_offset, width, height, depth, bitpix = _find_image_hdu(
        stream, cancel_event=cancel_event, seekable=seekable
    )
    _emit_progress(progress_callback, 20)
    is_float = bitpix < 0
    bscale = _header_float(header, "BSCALE", 1.0)
    # Standard FITS display puts row 0 at the bottom (matching Siril, DS9, fv),
    # even when ROWORDER='TOP-DOWN' is carried over from capture metadata.
    bayer_top_down = _is_top_down(header)

    if depth == 3:
        out_width, out_height = _target_size(width, height, max_dimension)
        r_data, g_data, b_data = _read_downscaled_rgb_planes(
            stream,
            data_offset,
            width,
            height,
            bitpix,
            out_width,
            out_height,
            seekable=seekable,
            top_down=False,
            cancel_event=cancel_event,
        )
        _check_cancel(cancel_event)
        # Shared stretch preserves color balance on calibrated RGB FITS cubes.
        ranges = _combined_range(r_data, g_data, b_data, is_float=is_float)
        _write_rgb_output(
            output_path,
            out_width,
            out_height,
            r_data,
            g_data,
            b_data,
            bitpix,
            bscale,
            ranges,
            output_format=output_format,
            cancel_event=cancel_event,
        )
        _emit_progress(progress_callback, 100)
        return output_path

    bayer_pattern = _get_bayer_pattern(header)
    if bayer_pattern is not None and width >= 2 and height >= 2:
        blocks_w = width // 2
        blocks_h = height // 2
        out_width, out_height = _target_size(blocks_w, blocks_h, max_dimension)
        x_offset = int(header.get("XBAYROFF", 0) or 0)
        y_offset = int(header.get("YBAYROFF", 0) or 0)
        r_data, g_data, b_data = _read_debayered_superpixels(
            stream,
            data_offset,
            width,
            height,
            bitpix,
            out_width,
            out_height,
            pattern=bayer_pattern,
            x_offset=x_offset,
            y_offset=y_offset,
            bayer_top_down=bayer_top_down,
            seekable=seekable,
            cancel_event=cancel_event,
        )
        _check_cancel(cancel_event)
        # Per-channel stretch balances raw OSC/Bayer captures instead of showing green.
        ranges = (
            _display_range_raw(r_data, is_float=is_float),
            _display_range_raw(g_data, is_float=is_float),
            _display_range_raw(b_data, is_float=is_float),
        )
        _write_rgb_output(
            output_path,
            out_width,
            out_height,
            r_data,
            g_data,
            b_data,
            bitpix,
            bscale,
            ranges,
            output_format=output_format,
            cancel_event=cancel_event,
        )
        _emit_progress(progress_callback, 100)
        return output_path

    out_width, out_height = _target_size(width, height, max_dimension)
    data = _read_downscaled_pixels(
        stream,
        data_offset,
        width,
        height,
        bitpix,
        out_width,
        out_height,
        seekable=seekable,
        top_down=False,
        cancel_event=cancel_event,
    )
    _check_cancel(cancel_event)
    raw_low, raw_high = _display_range_raw(data, is_float=is_float)
    _write_grayscale_output(
        output_path,
        out_width,
        out_height,
        data,
        bitpix,
        bscale,
        raw_low,
        raw_high,
        output_format=output_format,
        cancel_event=cancel_event,
    )
    _emit_progress(progress_callback, 100)
    return output_path


def render_fits(
    fits_path,
    output_path,
    max_dimension=None,
    temp_dir=None,
    cancel_event=None,
    progress_callback=None,
    output_format=None,
):
    fmt = _resolve_output_format(output_path, output_format)
    copy_emitted = [False]

    def _copy_progress(pct):
        copy_emitted[0] = True
        _emit_progress(progress_callback, pct)

    local_path, should_delete = _acquire_local(
        fits_path,
        temp_dir,
        cancel_event=cancel_event,
        progress_callback=_copy_progress if progress_callback is not None else None,
    )
    decode_progress = None if copy_emitted[0] else progress_callback
    try:
        with open(local_path, "rb") as raw_stream:
            is_gzip = raw_stream.read(2) == b"\x1f\x8b"

        _emit_progress(decode_progress, 10)
        if is_gzip:
            with gzip.open(local_path, "rb") as stream:
                return _render_from_stream(
                    stream,
                    output_path,
                    max_dimension,
                    seekable=False,
                    cancel_event=cancel_event,
                    progress_callback=decode_progress,
                    output_format=fmt,
                )
        if np is not None:
            return _render_fits_memmap_numpy(
                local_path,
                output_path,
                max_dimension,
                output_format=fmt,
                cancel_event=cancel_event,
                progress_callback=decode_progress,
            )
        with open(local_path, "rb") as stream:
            return _render_from_stream(
                stream,
                output_path,
                max_dimension,
                seekable=True,
                cancel_event=cancel_event,
                progress_callback=decode_progress,
                output_format=fmt,
            )
    finally:
        if should_delete:
            _safe_remove(local_path)
