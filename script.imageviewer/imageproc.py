import os
import struct
import tempfile
import zlib

try:
    import xbmcvfs
except ImportError:
    xbmcvfs = None

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
    ImageOps = None


SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
OUT_CH_TO_COLOR_TYPE = {1: 0, 3: 2, 4: 6}

if Image is not None:
    _RESAMPLE = getattr(Image, "Resampling", Image).BILINEAR
    # Allow legitimately large high-resolution images (e.g. panoramas, astro mosaics)
    # to be opened and downscaled instead of raising DecompressionBombError.
    Image.MAX_IMAGE_PIXELS = None
else:
    _RESAMPLE = None


class CancelledError(Exception):
    """Raised when an in-progress image operation is cancelled."""


def has_pillow():
    return Image is not None


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError()


def _emit_progress(progress_callback, pct):
    if progress_callback is None:
        return
    try:
        progress_callback(pct)
    except Exception:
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
    fd, local_tmp = tempfile.mkstemp(prefix="iv_", suffix=".tmp", dir=temp_dir)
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


def _safe_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _read_prefix(path, count):
    if os.path.isfile(path):
        with open(path, "rb") as stream:
            return stream.read(count)

    if xbmcvfs is None:
        return b""

    vfs_file = xbmcvfs.File(path)
    try:
        data = vfs_file.readBytes(count)
        return bytes(data) if data else b""
    finally:
        vfs_file.close()


def _read_chunk(stream):
    length_data = stream.read(4)
    if len(length_data) < 4:
        raise ValueError("Unexpected end of PNG file")
    length = struct.unpack(">I", length_data)[0]
    kind = stream.read(4)
    data = stream.read(length)
    crc = stream.read(4)
    if len(kind) != 4 or len(data) != length or len(crc) != 4:
        raise ValueError("Truncated PNG chunk")
    return kind, data


def _samples(row, bit_depth, count):
    if bit_depth == 8:
        return row[:count]
    if bit_depth == 16:
        # Big-endian 16-bit PNG: the high byte is already sample >> 8.
        return row[0:count * 2:2]

    values = bytearray(count)
    mask = (1 << bit_depth) - 1
    samples_per_byte = 8 // bit_depth
    idx = 0
    for byte in row:
        shift = 8 - bit_depth
        for _ in range(samples_per_byte):
            if idx >= count:
                return values
            values[idx] = (byte >> shift) & mask
            shift -= bit_depth
            idx += 1
    return values


def png_info(path):
    """Read only the 33-byte PNG signature + IHDR chunk (no full copy)."""
    try:
        header = _read_prefix(path, 33)
        if len(header) < 33 or header[:8] != SIGNATURE:
            return None
        length = struct.unpack(">I", header[8:12])[0]
        if length != 13 or header[12:16] != b"IHDR":
            return None
        width, height, bit_depth, color_type, compression, filt, interlace = (
            struct.unpack(">IIBBBBB", header[16:29])
        )
        return {
            "width": width,
            "height": height,
            "bit_depth": bit_depth,
            "color_type": color_type,
            "compression": compression,
            "filter": filt,
            "interlace": interlace,
        }
    except Exception:
        return None


def _undo_filter(filter_type, row, previous, bpp, row_bytes):
    if filter_type == 0:
        return
    if filter_type == 1:
        for index in range(bpp, row_bytes):
            row[index] = (row[index] + row[index - bpp]) & 0xFF
    elif filter_type == 2:
        for index in range(row_bytes):
            row[index] = (row[index] + previous[index]) & 0xFF
    elif filter_type == 3:
        for index in range(bpp):
            row[index] = (row[index] + (previous[index] >> 1)) & 0xFF
        for index in range(bpp, row_bytes):
            row[index] = (
                row[index] + ((row[index - bpp] + previous[index]) >> 1)
            ) & 0xFF
    elif filter_type == 4:
        # For the first bpp bytes, left=0 and up_left=0, so Paeth(0, up, 0) == up.
        for index in range(bpp):
            row[index] = (row[index] + previous[index]) & 0xFF
        for index in range(bpp, row_bytes):
            left = row[index - bpp]
            up = previous[index]
            up_left = previous[index - bpp]
            prediction = left + up - up_left
            d_left = abs(prediction - left)
            d_up = abs(prediction - up)
            d_up_left = abs(prediction - up_left)
            if d_left <= d_up and d_left <= d_up_left:
                predictor = left
            elif d_up <= d_up_left:
                predictor = up
            else:
                predictor = up_left
            row[index] = (row[index] + predictor) & 0xFF
    else:
        raise ValueError("Unknown PNG filter type: %d" % filter_type)


def _encode_png(stream, width, height, pixels, color_type, compress_level=1):
    channels = {0: 1, 2: 3, 6: 4}[color_type]
    stride = width * channels
    if len(pixels) != stride * height:
        raise ValueError("PNG pixel data has the wrong size")

    def write_chunk(kind, data):
        stream.write(struct.pack(">I", len(data)))
        stream.write(kind)
        stream.write(data)
        crc = zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF
        stream.write(struct.pack(">I", crc))

    stream.write(SIGNATURE)
    write_chunk(
        b"IHDR",
        struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0),
    )

    compressor = zlib.compressobj(compress_level)
    view = memoryview(pixels)
    row_buf = bytearray(1 + stride)
    row_buf[0] = 0
    for y in range(height):
        start = y * stride
        row_buf[1:] = view[start:start + stride]
        compressed = compressor.compress(row_buf)
        if compressed:
            write_chunk(b"IDAT", compressed)

    compressed = compressor.flush()
    if compressed:
        write_chunk(b"IDAT", compressed)
    write_chunk(b"IEND", b"")


def normalize_target_box(max_dimension):
    """Normalize an int cap or (max_w, max_h) tuple into (max_w, max_h) or None."""
    if max_dimension is None:
        return None
    if isinstance(max_dimension, (tuple, list)):
        w, h = int(max_dimension[0]), int(max_dimension[1])
        return (w, h) if w > 0 and h > 0 else None
    dim = int(max_dimension)
    return (dim, dim) if dim > 0 else None


def _target_size(width, height, max_dimension):
    box = normalize_target_box(max_dimension)
    if box is None:
        return width, height
    max_w, max_h = box
    if width <= max_w and height <= max_h:
        return width, height
    ratio = min(max_w / float(width), max_h / float(height))
    return max(1, int(round(width * ratio))), max(1, int(round(height * ratio)))


def _build_resample_indices(src_len, dst_len):
    if dst_len >= src_len:
        return list(range(src_len))
    return [int(i * src_len / dst_len) for i in range(dst_len)]


def decode_png(path, max_dimension=None, temp_dir=None, cancel_event=None, progress_callback=None):
    """Stream-decode and optionally downscale a non-interlaced PNG.

    Returns (width, height, pixels_bytes, out_channels) where out_channels is
    1 (grayscale), 3 (RGB), or 4 (RGBA).
    """
    copy_emitted = [False]

    def _copy_progress(pct):
        copy_emitted[0] = True
        _emit_progress(progress_callback, pct)

    local_path, should_delete = _acquire_local(
        path,
        temp_dir,
        cancel_event=cancel_event,
        progress_callback=_copy_progress if progress_callback is not None else None,
    )
    if copy_emitted[0]:
        progress_callback = None
    try:
        with open(local_path, "rb") as stream:
            if stream.read(8) != SIGNATURE:
                raise ValueError("Not a PNG file")

            width = height = bit_depth = color_type = interlace = None
            palette = None
            transparent = None
            decompressor = zlib.decompressobj()

            while True:
                kind, data = _read_chunk(stream)
                if kind == b"IHDR":
                    (
                        width,
                        height,
                        bit_depth,
                        color_type,
                        compression,
                        filt,
                        interlace,
                    ) = struct.unpack(">IIBBBBB", data)
                    if compression != 0 or filt != 0:
                        raise ValueError("Unsupported PNG compression")
                    if interlace != 0:
                        raise ValueError("Interlaced PNG not supported")
                    break
                if kind == b"IEND":
                    raise ValueError("No IHDR")

            channels = CHANNELS[color_type]
            bits_per_pixel = channels * bit_depth
            row_bytes = (width * bits_per_pixel + 7) // 8
            bpp = max(1, (bits_per_pixel + 7) // 8)

            new_width, new_height = _target_size(width, height, max_dimension)
            scale_x = new_width != width
            scale_y = new_height != height
            src_y_list = _build_resample_indices(height, new_height) if scale_y else None
            src_x_list = _build_resample_indices(width, new_width) if scale_x else None
            next_target_pos = 0
            next_target_y = src_y_list[0] if src_y_list else 0

            # Grayscale opaque -> 1 channel; alpha -> 4; otherwise -> 3.
            out_ch = None
            if color_type != 3:
                if color_type == 0:
                    out_ch = 1
                elif color_type in (4, 6):
                    out_ch = 4
                else:
                    out_ch = 3

            gray_lut = None
            if color_type == 0 and bit_depth < 8:
                maximum = (1 << bit_depth) - 1
                gray_lut = bytes(v * 255 // maximum for v in range(maximum + 1))

            output_rows = []
            previous = bytearray(row_bytes)
            pending = bytearray()
            pending_pos = 0
            row_index = 0
            row_span = row_bytes + 1
            last_pct = -1

            def ensure_palette_setup():
                nonlocal out_ch
                if out_ch is None:
                    if palette is None:
                        raise ValueError("PNG palette chunk missing")
                    out_ch = 4 if transparent is not None else 3

            def extract_row(row):
                if color_type == 3:
                    ensure_palette_setup()
                    samples = _samples(row, bit_depth, width)
                    row_out = bytearray(new_width * out_ch)
                    pal_len = len(palette)
                    trns_len = len(transparent) if transparent is not None else 0
                    xs = src_x_list if scale_x else range(width)
                    out_pos = 0
                    for px in xs:
                        p_idx = samples[px] * 3
                        if p_idx + 2 >= pal_len:
                            raise ValueError("PNG palette index out of range")
                        row_out[out_pos] = palette[p_idx]
                        row_out[out_pos + 1] = palette[p_idx + 1]
                        row_out[out_pos + 2] = palette[p_idx + 2]
                        if out_ch == 4:
                            idx = samples[px]
                            row_out[out_pos + 3] = (
                                transparent[idx] if idx < trns_len else 255
                            )
                        out_pos += out_ch
                    return row_out

                # Fast path for 8-bit and 16-bit non-palette PNGs.
                if bit_depth == 8:
                    if not scale_x and color_type in (0, 2, 6):
                        return bytes(row)
                    if color_type == 0:
                        if scale_x:
                            return bytes(row[px] for px in src_x_list)
                        return bytes(row)
                    if color_type == 2:
                        row_out = bytearray(new_width * 3)
                        out_pos = 0
                        for px in src_x_list:
                            s = px * 3
                            row_out[out_pos:out_pos + 3] = row[s:s + 3]
                            out_pos += 3
                        return row_out
                    if color_type == 6:
                        row_out = bytearray(new_width * 4)
                        out_pos = 0
                        for px in src_x_list:
                            s = px * 4
                            row_out[out_pos:out_pos + 4] = row[s:s + 4]
                            out_pos += 4
                        return row_out
                    # color_type == 4 (LA -> RGBA)
                    row_out = bytearray(new_width * 4)
                    xs = src_x_list if scale_x else range(width)
                    out_pos = 0
                    for px in xs:
                        s = px * 2
                        g = row[s]
                        row_out[out_pos] = g
                        row_out[out_pos + 1] = g
                        row_out[out_pos + 2] = g
                        row_out[out_pos + 3] = row[s + 1]
                        out_pos += 4
                    return row_out

                samples = _samples(row, bit_depth, width * channels)
                if color_type == 0:
                    if gray_lut is not None:
                        if scale_x:
                            return bytes(gray_lut[samples[px]] for px in src_x_list)
                        return bytes(gray_lut[v] for v in samples)
                    if scale_x:
                        return bytes(samples[px] for px in src_x_list)
                    return bytes(samples)
                if color_type == 2:
                    xs = src_x_list if scale_x else range(width)
                    row_out = bytearray(new_width * 3)
                    out_pos = 0
                    for px in xs:
                        s = px * 3
                        row_out[out_pos] = samples[s]
                        row_out[out_pos + 1] = samples[s + 1]
                        row_out[out_pos + 2] = samples[s + 2]
                        out_pos += 3
                    return row_out
                if color_type == 6:
                    xs = src_x_list if scale_x else range(width)
                    row_out = bytearray(new_width * 4)
                    out_pos = 0
                    for px in xs:
                        s = px * 4
                        row_out[out_pos] = samples[s]
                        row_out[out_pos + 1] = samples[s + 1]
                        row_out[out_pos + 2] = samples[s + 2]
                        row_out[out_pos + 3] = samples[s + 3]
                        out_pos += 4
                    return row_out
                # color_type == 4 (LA -> RGBA)
                xs = src_x_list if scale_x else range(width)
                row_out = bytearray(new_width * 4)
                out_pos = 0
                for px in xs:
                    s = px * 2
                    g = samples[s]
                    row_out[out_pos] = g
                    row_out[out_pos + 1] = g
                    row_out[out_pos + 2] = g
                    row_out[out_pos + 3] = samples[s + 1]
                    out_pos += 4
                return row_out

            def process_pending():
                nonlocal row_index, previous, next_target_pos, next_target_y, pending_pos, last_pct
                offset = pending_pos
                pending_len = len(pending)
                while pending_len - offset >= row_span and row_index < height:
                    if row_index % 64 == 0:
                        _check_cancel(cancel_event)
                        if progress_callback and height > 0:
                            pct = min(99, int(row_index * 100 / height))
                            if pct >= last_pct + 5:
                                last_pct = pct
                                try:
                                    progress_callback(pct)
                                except Exception:
                                    pass
                    filter_type = pending[offset]
                    row = bytearray(pending[offset + 1:offset + row_span])
                    offset += row_span

                    # Always unfilter every scanline so later rows referencing
                    # `previous` (Up/Average/Paeth) are reconstructed accurately.
                    _undo_filter(filter_type, row, previous, bpp, row_bytes)

                    if not scale_y:
                        output_rows.append(extract_row(row))
                    elif next_target_pos < new_height and row_index == next_target_y:
                        output_rows.append(extract_row(row))
                        next_target_pos += 1
                        if next_target_pos < new_height:
                            next_target_y = src_y_list[next_target_pos]

                    previous = row
                    row_index += 1
                pending_pos = offset
                if pending_pos >= 65536 or pending_pos == pending_len:
                    if pending_pos:
                        del pending[:pending_pos]
                        pending_pos = 0

            while True:
                _check_cancel(cancel_event)
                kind, data = _read_chunk(stream)
                if kind == b"PLTE":
                    palette = data
                elif kind == b"tRNS":
                    transparent = data
                elif kind == b"IDAT":
                    pending.extend(decompressor.decompress(data))
                    process_pending()
                    if scale_y and next_target_pos >= new_height:
                        break
                elif kind == b"IEND":
                    pending.extend(decompressor.flush())
                    process_pending()
                    break

            if not output_rows:
                raise ValueError("No image rows decoded")
            if color_type == 3:
                ensure_palette_setup()
            actual_height = len(output_rows)
            actual_width = len(output_rows[0]) // out_ch
            pixels = b"".join(output_rows)
    finally:
        if should_delete:
            _safe_remove(local_path)

    return actual_width, actual_height, pixels, out_ch


def _get_exif_orientation(img):
    try:
        exif = img.getexif()
        return exif.get(274, 1) if exif else 1
    except Exception:
        return 1


def _is_actually_transparent(img):
    """Return True if the image has an alpha channel with any pixel < 255."""
    mode = img.mode
    if mode in ("RGBA", "LA", "RGBa", "La"):
        try:
            extrema = img.getextrema()
            alpha_min = extrema[-1][0]
            return alpha_min < 255
        except Exception:
            return True
    if mode == "PA":
        return True
    if mode in ("P", "L") and "transparency" in img.info:
        return True
    return False


def _has_alpha_channel(img):
    if img.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
        return True
    if img.mode in ("P", "L") and "transparency" in img.info:
        return True
    return False


def _reduce_before_thumbnail(img, target_w, target_h):
    """Fast integer box-average pre-downscale in C before final resize."""
    if not hasattr(img, "reduce"):
        return img
    src_w, src_h = img.size
    if target_w <= 0 or target_h <= 0:
        return img
    factor = min(src_w // target_w, src_h // target_h)
    if factor >= 2:
        try:
            return img.reduce(factor)
        except Exception:
            return img
    return img


def _normalize_pillow_mode(img, keep_alpha):
    mode = img.mode
    if keep_alpha:
        return img.convert("RGBA") if mode != "RGBA" else img

    if mode in ("I;16", "I;16B", "I;16L", "I;16N"):
        # Pillow clips values > 255 in convert("L") on 16-bit images; scale down instead.
        return img.point(lambda v: v * (1.0 / 256.0)).convert("L")
    if mode in ("I", "F"):
        extrema = img.getextrema()
        low, high = extrema if isinstance(extrema, tuple) else (0, 255)
        if high > low:
            scale = 255.0 / (high - low)
            offset = -low * scale
            return img.point(lambda v: v * scale + offset).convert("L")
        return img.convert("L")
    if mode in ("L", "RGB"):
        return img
    return img.convert("RGB")


def prepare_with_pillow(
    path,
    output_base,
    max_dimension=None,
    temp_dir=None,
    is_png=False,
    cancel_event=None,
    progress_callback=None,
):
    """Prepare/downscale an image using Pillow.

    `max_dimension` may be an int or a (max_width, max_height) bounding box.
    Returns the cached output path if a converted/resized file was written, or
    None if the original file can be passed straight to Kodi.
    """
    if Image is None:
        raise RuntimeError("Pillow is not available")

    _check_cancel(cancel_event)
    local_path, should_delete = _acquire_local(
        path,
        temp_dir,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
    )
    tmp_path = None
    try:
        with Image.open(local_path) as img:
            width, height = img.size
            orientation = _get_exif_orientation(img)
            needs_rotate = orientation not in (1, None)
            swaps_axes = orientation in (5, 6, 7, 8)

            box = normalize_target_box(max_dimension)
            if box is not None:
                max_w, max_h = box
                disp_w, disp_h = (height, width) if swaps_axes else (width, height)
                needs_resize = disp_w > max_w or disp_h > max_h
                pre_box = (max_h, max_w) if swaps_axes else (max_w, max_h)
            else:
                needs_resize = False
                pre_box = None

            needs_png_norm = is_png and img.mode not in ("RGB", "RGBA", "L")

            if not needs_rotate and not needs_resize and not needs_png_norm:
                return None

            _check_cancel(cancel_event)
            # Ask libjpeg-turbo to decode at reduced DCT resolution for huge JPEGs.
            if img.format == "JPEG" and needs_resize and pre_box is not None:
                try:
                    draft_mode = "L" if img.mode == "L" else "RGB"
                    img.draft(draft_mode, pre_box)
                except Exception:
                    pass

            # Downscale *before* EXIF transpose and mode conversion whenever
            # supported so we avoid allocating/converting full-size buffers.
            if img.mode in ("L", "LA", "RGB", "RGBA", "CMYK", "YCbCr", "LAB", "HSV"):
                img.load()
                if needs_resize and pre_box is not None:
                    img = _reduce_before_thumbnail(img, pre_box[0], pre_box[1])
                    if img.size[0] > pre_box[0] or img.size[1] > pre_box[1]:
                        img.thumbnail(pre_box, _RESAMPLE)
                _check_cancel(cancel_event)
                if needs_rotate and ImageOps is not None:
                    img = ImageOps.exif_transpose(img)
                keep_alpha = _is_actually_transparent(img)
                img = _normalize_pillow_mode(img, keep_alpha)
            else:
                # Modes like P, PA, I, F, I;16: normalize first for safe BILINEAR resize.
                img.load()
                _check_cancel(cancel_event)
                keep_alpha = _has_alpha_channel(img)
                img = _normalize_pillow_mode(img, keep_alpha)
                if needs_resize and pre_box is not None:
                    img = _reduce_before_thumbnail(img, pre_box[0], pre_box[1])
                    if img.size[0] > pre_box[0] or img.size[1] > pre_box[1]:
                        img.thumbnail(pre_box, _RESAMPLE)
                _check_cancel(cancel_event)
                if needs_rotate and ImageOps is not None:
                    img = ImageOps.exif_transpose(img)
                if keep_alpha and not _is_actually_transparent(img):
                    keep_alpha = False
                    img = img.convert("RGB")

            if box is not None and (img.size[0] > box[0] or img.size[1] > box[1]):
                img.thumbnail(box, _RESAMPLE)

            _check_cancel(cancel_event)
            if keep_alpha:
                output_path = output_base + ".png"
                tmp_path = output_path + ".tmp"
                img.save(tmp_path, format="PNG", compress_level=1)
            else:
                output_path = output_base + ".jpg"
                tmp_path = output_path + ".tmp"
                img.save(tmp_path, format="JPEG", quality=90, optimize=False)

            os.replace(tmp_path, output_path)
            tmp_path = None
            return output_path
    finally:
        _safe_remove(tmp_path)
        if should_delete:
            _safe_remove(local_path)


def prepare_png(
    path,
    output_path,
    max_dimension=None,
    info=None,
    temp_dir=None,
    cancel_event=None,
    progress_callback=None,
):
    """Pure-Python PNG normalizer/downscaler fallback."""
    if info is None:
        info = png_info(path)
    if info is None:
        raise ValueError("Not a PNG file")
    if info["interlace"] != 0:
        raise ValueError("Interlaced PNG not supported")
    box = normalize_target_box(max_dimension)
    within_bounds = box is None or (info["width"] <= box[0] and info["height"] <= box[1])
    if (
        info["bit_depth"] == 8
        and info["color_type"] in (0, 2, 6)
        and within_bounds
    ):
        return path

    width, height, pixels, out_ch = decode_png(
        path,
        max_dimension=max_dimension,
        temp_dir=temp_dir,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
    )
    encode_color = OUT_CH_TO_COLOR_TYPE[out_ch]

    _check_cancel(cancel_event)
    # Output path is local (add-on profile cache); use plain open() so raw
    # PNG bytes are written without xbmcvfs UTF-8 encoding.
    with open(output_path, "wb") as stream:
        _encode_png(stream, width, height, pixels, encode_color, compress_level=1)
    if progress_callback:
        try:
            progress_callback(100)
        except Exception:
            pass
    return output_path
