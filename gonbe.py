"""
GONBE - a from-scratch image codec.

Format: .gonbe
Pipeline (lossless):
  1. Container  : "GONBE" magic + header
  2. Color TF   : subtract-green (reversible)  -- decorrelates RGB, WebP-style
  3. Predictor  : MED (Median Edge Detection) 2D predictor per channel
  4. Residual   : signed -> unsigned zigzag map
  5. Entropy    : rANS (range Asymmetric Numeral Systems), static model, from scratch

Lossy:
  - quantize residuals (divide by Q) before entropy; dequant on decode.

CLI:
  python gonbe.py encode  in.png  out.gonbe  [-q 100]
  python gonbe.py decode  in.gonbe  out.png
  python gonbe.py info    in.gonbe
  python gonbe.py bench   in.png   [-q 100]    # roundtrip + size report
"""

import sys
import struct
import time
import os
import argparse
import numpy as np
from PIL import Image
import ctypes

# ── Load C-accelerated DPCM if available ──
_dpcm_dll = None
try:
    _dll_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gonbe_dpcm.dll")
    _dpcm_dll = ctypes.CDLL(_dll_path)
    _dpcm_dll.dpcm_encode_c.argtypes = [
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_int32), ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ]
    _dpcm_dll.dpcm_decode_c.argtypes = [
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.c_int, ctypes.c_int,
    ]
except Exception:
    _dpcm_dll = None  # fall back to pure Python

# ── Load C-accelerated rANS decoder if available ──
_rans_dll = None
try:
    _rans_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gonbe_rans.dll")
    _rans_dll = ctypes.CDLL(_rans_path)
    _rans_dll.rans_decode_c.argtypes = [
        ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(ctypes.c_uint32), ctypes.c_int,
        ctypes.POINTER(ctypes.c_int32),
    ]
except Exception:
    _rans_dll = None  # fall back to pure Python

HEADER_FMT = "<5sBBHHB"  # magic, version, flags, width, height, mode
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 12 bytes (little-endian, no padding)
MAGIC = b"GONBE"
VERSION = 1
# flags: bit0 = has_alpha, bit1 = lossy
FLAG_ALPHA = 0x01
FLAG_LOSSY = 0x02
MODE_LOSSLESS = 0
MODE_LOSSY = 1

# ---------------------------------------------------------------------------
# rANS  --  range Asymmetric Numeral Systems, 32-bit state, byte renorm.
#           Fully from scratch. M (total freq) is a power of two for masking.
# ---------------------------------------------------------------------------
RANS_L = 1 << 23          # lower bound on state (L > M, L/M = 2^7)
RANS_M_BITS = 16
RANS_M = 1 << RANS_M_BITS # total frequency (power of two)
RANS_MASK = RANS_M - 1
RANS_RENORM_SCALE = (RANS_L << 8) // RANS_M   # = 2^15; per-symbol encode threshold unit


def _normalize_freqs(counts, M=RANS_M):
    """Scale raw counts so they sum exactly to M (power of two)."""
    n = len(counts)
    out = [0] * n
    total = sum(counts)
    if total == 0:
        out[0] = M
        return out
    # first pass: scale, floor, keep at least 1 for nonzero symbols
    for i in range(n):
        if counts[i] == 0:
            continue
        scaled = (counts[i] * M) // total
        out[i] = max(1, scaled)
    # correct rounding drift
    diff = M - sum(out)
    if diff == 0:
        return out
    # distribute remaining by largest fractional remainder
    if diff > 0:
        # add to symbols with biggest remainder, one each
        rem = []
        for i in range(n):
            if counts[i] == 0:
                continue
            exact = counts[i] * M / total
            rem.append((exact - out[i], i))
        rem.sort(reverse=True)
        k = 0
        while diff > 0:
            out[rem[k % len(rem)][1]] += 1
            diff -= 1
            k += 1
    else:
        # remove from symbols with smallest remainder, never below 1
        rem = []
        for i in range(n):
            if out[i] > 1:
                exact = counts[i] * M / total
                rem.append((out[i] - exact, i))
        rem.sort()
        k = 0
        while diff < 0 and rem:
            i = rem[k % len(rem)][1]
            if out[i] > 1:
                out[i] -= 1
                diff += 1
            k += 1
            if k > 10 * n:
                break
    return out


def rans_encode(symbols, freqs):
    """Encode a list/array of integer symbols. Returns bytes.
    freqs: normalized frequencies summing to RANS_M (len = alphabet size).
    """
    # build cumulative starts
    starts = [0] * len(freqs)
    s = 0
    for i in range(len(freqs)):
        starts[i] = s
        s += freqs[i]
    assert s == RANS_M, f"freqs sum {s} != {RANS_M}"

    out = bytearray()
    x = RANS_L
    sym = symbols
    n = len(sym)
    # Encode in reverse so the decoder reads forward.
    # Renorm threshold: emit a byte while x >= (L<<8)/M * f = f * 2^15.
    # This keeps x < f * (L<<8)/M so that after the C-step x stays < (L<<8),
    # i.e. the state never exceeds 31 bits (x < 2^31).
    for idx in range(n - 1, -1, -1):
        c = sym[idx]
        f = freqs[c]
        if f == 0:
            raise ValueError(f"symbol {c} has zero frequency")
        limit = f * RANS_RENORM_SCALE
        while x >= limit:
            out.append(x & 0xFF)
            x >>= 8
        # x = (x // f) * M + start + (x % f)
        x = (x // f) * RANS_M + starts[c] + (x % f)
    # flush 4 bytes of final state, LSB first
    for _ in range(4):
        out.append(x & 0xFF)
        x >>= 8
    return bytes(out)


def rans_decode_fast(data, count, freqs):
    """Decode using C DLL if available, else fall back to pure Python."""
    if _rans_dll is not None and count > 0:
        enc_buf = np.frombuffer(data, dtype=np.uint8)
        freqs_arr = np.ascontiguousarray(freqs, dtype=np.uint32)
        out_arr = np.zeros(count, dtype=np.int32)
        _rans_dll.rans_decode_c(
            enc_buf.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
            len(data), count,
            freqs_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
            len(freqs),
            out_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)))
        return out_arr.tolist()
    return rans_decode(data, count, freqs)


def rans_decode(data, count, freqs):
    """Decode `count` symbols from rANS stream. Returns list of ints."""
    starts = [0] * len(freqs)
    s = 0
    for i in range(len(freqs)):
        starts[i] = s
        s += freqs[i]
    # build slot table: value in [0,M) -> symbol
    slot = [0] * RANS_M
    for sym_id in range(len(freqs)):
        for v in range(starts[sym_id], starts[sym_id] + freqs[sym_id]):
            slot[v] = sym_id

    # read 4-byte state from the END of data (we wrote it last, but bytes
    # were appended in encode order; the flush wrote LSB first, so the last
    # 4 bytes are the state with the final byte being the MSB).
    pos = len(data)
    x = 0
    for _ in range(4):
        pos -= 1
        x = (x << 8) | data[pos]
    # now `pos` points just before the flushed state; the renorm bytes were
    # appended during encode (LSB first) BEFORE the flush, so they sit at the
    # front. Decoder reads renorm bytes by moving `pos` backward.
    out = [0] * count
    for i in range(count):
        s_val = x & RANS_MASK
        c = slot[s_val]
        f = freqs[c]
        # x = f * (x >> M_bits) + (x & MASK) - start
        x = f * (x >> RANS_M_BITS) + (x & RANS_MASK) - starts[c]
        # renormalize: pull bytes until x >= L
        while x < RANS_L:
            pos -= 1
            x = (x << 8) | data[pos]
        out[i] = c
    return out


# ---------------------------------------------------------------------------
# Color transform: subtract-green (reversible)
#   R' = R - G ; B' = B - G ; G' = G
# ---------------------------------------------------------------------------
def color_fwd(rgb):
    """rgb: HxWx3 uint8 -> int16 HxWx3."""
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    r2 = r - g
    b2 = b - g
    return np.stack([r2, g, b2], axis=-1)


def color_inv(ch):
    """ch: int16 HxWx3 -> uint8 HxWx3."""
    r = ch[..., 0] + ch[..., 1]
    g = ch[..., 1]
    b = ch[..., 2] + ch[..., 1]
    return np.stack([r, g, b], axis=-1).clip(0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# MED (Median Edge Detection) predictor, vectorized.
#   pred = med(A,B,C) where A=left, B=up, C=up-left
#   med = A+B-C  clamped toward B  (standard LOCO-I / JPEG-LS predictor)
# ---------------------------------------------------------------------------
def _med(a, b, c):
    """Single-pixel MED (LOCO-I) predictor. a=left, b=up, c=up-left."""
    if c >= max(a, b):
        return min(a, b)
    if c <= min(a, b):
        return max(a, b)
    return a + b - c


def med_predict(arr):
    """arr: 2D int array HxW. Vectorized open-loop MED (left/up/up-left from
    the ORIGINAL signal). Used by lossless encode; there the reconstructed
    signal equals the original, so the decoder's closed-loop scan matches."""
    A = np.zeros_like(arr); B = np.zeros_like(arr); C = np.zeros_like(arr)
    A[:, 1:] = arr[:, :-1]
    B[1:, :] = arr[:-1, :]
    C[1:, 1:] = arr[:-1, :-1]
    pred = A + B - C
    cond_up = (C >= np.maximum(A, B))
    cond_left = (C <= np.minimum(A, B))
    pred = np.where(cond_up, np.minimum(A, B), pred)
    pred = np.where(cond_left, np.maximum(A, B), pred)
    return pred


def residuals(arr):
    """Lossless: arr 2D int -> signed residuals (arr - med_predict)."""
    return arr.astype(np.int32) - med_predict(arr)


def _dpcm_scan(arr, q):
    """Closed-loop DPCM with dead-zone quantization. Uses C DLL if available,
    falls back to pure Python otherwise.
    q=1 -> lossless; q>1 -> quantize. Returns (residuals, reconstructed)."""
    h, w = arr.shape
    a = np.ascontiguousarray(arr, dtype=np.int32)
    resq = np.zeros((h, w), dtype=np.int32)
    recon = np.zeros((h, w), dtype=np.int32)
    if _dpcm_dll is not None:
        _dpcm_dll.dpcm_encode_c(
            a.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            resq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            recon.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            h, w, q)
        return resq, recon
    # pure Python fallback
    ol = recon.tolist(); al = a.tolist(); rl = resq.tolist()
    for y in range(h):
        row_a = al[y]; row_o = ol[y]; row_r = rl[y]
        prev_o = ol[y - 1] if y > 0 else None
        for x in range(w):
            left = row_o[x - 1] if x > 0 else 0
            up = prev_o[x] if y > 0 else 0
            ul = prev_o[x - 1] if (x > 0 and y > 0) else 0
            pred = _med(left, up, ul)
            raw = row_a[x] - pred
            if q > 1:
                if -q < raw < q: qv = 0
                elif raw >= q: qv = (raw + (q >> 1)) // q
                else: qv = -((-raw + (q >> 1)) // q)
            else: qv = raw
            row_o[x] = pred + qv * q
            row_r[x] = qv
    return np.array(rl, dtype=np.int32), np.array(ol, dtype=np.int32)


def dpcm_quantize(arr, q):
    """Closed-loop lossy DPCM (predict from reconstructed signal)."""
    if q <= 1:
        return arr.astype(np.int32) - med_predict(arr), arr.astype(np.int32).copy()
    return _dpcm_scan(arr, q)


def from_residuals(res):
    """Reconstruct 2D int from residuals. Uses C DLL if available."""
    h, w = res.shape
    r = np.ascontiguousarray(res, dtype=np.int32)
    out = np.zeros((h, w), dtype=np.int32)
    if _dpcm_dll is not None:
        _dpcm_dll.dpcm_decode_c(
            r.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            out.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            h, w)
        return out
    # pure Python fallback
    ol = out.tolist(); rl = r.tolist()
    for y in range(h):
        row_o = ol[y]; row_r = rl[y]
        prev_o = ol[y - 1] if y > 0 else None
        for x in range(w):
            left = row_o[x - 1] if x > 0 else 0
            up = prev_o[x] if y > 0 else 0
            ul = prev_o[x - 1] if (x > 0 and y > 0) else 0
            pred = _med(left, up, ul)
            row_o[x] = pred + row_r[x]
    return np.array(ol, dtype=np.int32)

def zigzag_encode(v):
    """signed int array -> unsigned (interleave sign bit)."""
    return ((v << 1) ^ (v >> 31)).astype(np.uint32)


def zigzag_decode(u):
    """unsigned -> signed."""
    return ((u >> 1) ^ -(u & 1)).astype(np.int32)


# ---------------------------------------------------------------------------
# Channel packing: residuals -> flat symbol array, plus per-channel metadata
# ---------------------------------------------------------------------------
def pack_channel(res_ch, lossy, q):
    """res_ch: 2D int32 signed residuals.
    Returns (symbols_list, maxsym) for entropy coding."""
    if lossy and q > 1:
        res_ch = np.round(res_ch / q).astype(np.int32)
    u = zigzag_encode(res_ch)
    maxsym = int(u.max()) if u.size else 0
    return u.ravel().tolist(), maxsym


def unpack_channel(symbols, shape, lossy, q):
    u = np.array(symbols, dtype=np.uint32).reshape(shape)
    res = zigzag_decode(u)
    if lossy and q > 1:
        res = res * q
    return from_residuals(res)


# ---------------------------------------------------------------------------
# Quality -> quantization step (lossy only). q in 1..100.
# ---------------------------------------------------------------------------
def quality_to_step(q):
    """q in 1..100 -> quantization step. Monotonically increasing as q falls.
    Maps q=99..1 onto step 2..64 via a smooth curve, so file size grows
    monotonically as quality drops."""
    if q >= 100:
        return 1
    if q <= 1:
        return 64
    # Two-zone curve: linear for high quality (fine control), power for low.
    # q=99->2, q=95->3, q=90->4, q=80->6, q=70->9, q=50->16, q=30->28, q=10->48
    t = (q - 1) / 99.0
    if t > 0.5:
        # high quality: linear from step 2 to ~8 (q=99 to q=50)
        step = round(2 + 6 * (1 - t) * 2)
    else:
        # low quality: power curve from ~8 to 64
        step = round(8 + 56 * (1 - t * 2) ** 2.0)
    return max(2, min(64, step))


# ---------------------------------------------------------------------------
# Encode / Decode
# ---------------------------------------------------------------------------
def encode_image(img, quality=100):
    """img: PIL Image. Returns bytes (.gonbe file content).
    Accepts any PIL mode (P, L, LA, CMYK, RGB, RGBA, …) — normalizes to
    RGB or RGBA first so palette indices / CMYK never leak into the codec."""
    lossy = quality < 100
    q = quality_to_step(quality) if lossy else 1

    # Normalize: anything with transparency -> RGBA, else -> RGB.
    # This catches palette (P), grayscale (L), LA, CMYK, etc.
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
    elif img.mode != "RGB":
        img = img.convert("RGB")
    arr = np.array(img)
    has_alpha = (arr.ndim == 3 and arr.shape[2] == 4)

    if arr.ndim == 2:
        # grayscale -> treat as RGB with all channels equal
        arr = np.stack([arr] * 3, axis=-1)
        has_alpha = False

    h, w = arr.shape[:2]
    if w > 0xFFFF or h > 0xFFFF:
        raise ValueError("dimensions exceed 16-bit header limit (65535)")

    alpha = None
    if has_alpha:
        alpha = arr[..., 3].astype(np.int32)
        rgb = arr[..., :3]
    else:
        rgb = arr

    ch = color_fwd(rgb)  # int16 HxWx3
    # channels: [R', G, B']  (R'=R-G, B'=B-G)
    planes = [ch[..., 0].astype(np.int32),
              ch[..., 1].astype(np.int32),
              ch[..., 2].astype(np.int32)]
    if has_alpha:
        planes.append(alpha)

    # predict + pack each channel.
    # Lossy uses closed-loop DPCM (predict from reconstructed signal so the
    # decoder's predictor context matches exactly); lossless uses open-loop
    # vectorized MED (reconstructed == original there, so contexts already match).
    all_syms = []
    chan_meta = []
    for p in planes:
        if lossy and q > 1:
            resq, _recon = dpcm_quantize(p, q)
            syms, maxsym = pack_channel(resq, False, 1)
        else:
            res = residuals(p)
            syms, maxsym = pack_channel(res, False, 1)
        all_syms.append(syms)
        chan_meta.append((maxsym, len(syms)))

    # Encode each channel. Two modes:
    #   marker 0 = rANS stream  (alsize + freq table + symcount + enclen + data)
    #   marker 1 = constant      (single sym value + symcount)  -- for flat channels
    payload = bytearray()
    for ci, syms in enumerate(all_syms):
        maxsym = chan_meta[ci][0]
        uniq = set(syms)
        if len(uniq) == 1:
            # constant channel: store the single symbol + count, no rANS overhead
            payload += struct.pack("<B", 1)
            payload += struct.pack("<I", syms[0])
            payload += struct.pack("<I", len(syms))
            continue
        payload += struct.pack("<B", 0)
        alsize = maxsym + 1
        counts = [0] * alsize
        for s in syms:
            counts[s] += 1
        freqs = _normalize_freqs(counts)
        payload += struct.pack("<I", alsize)
        payload += struct.pack("<%dI" % alsize, *freqs)
        payload += struct.pack("<I", len(syms))
        enc = rans_encode(syms, freqs)
        payload += struct.pack("<I", len(enc))
        payload += enc

    flags = (FLAG_ALPHA if has_alpha else 0) | (FLAG_LOSSY if lossy else 0)
    mode = MODE_LOSSY if lossy else MODE_LOSSLESS
    header = struct.pack(HEADER_FMT, MAGIC, VERSION, flags, w, h, mode)
    body_meta = struct.pack("<B", q)
    return header + body_meta + struct.pack("<I", len(payload)) + bytes(payload)


def decode_image(data):
    """data: .gonbe bytes. Returns PIL Image."""
    off = 0
    magic, ver, flags, w, h, mode = struct.unpack_from(HEADER_FMT, data, off)
    off += HEADER_SIZE
    if magic != MAGIC:
        raise ValueError("not a GONBE file")
    if ver != VERSION:
        raise ValueError(f"unsupported version {ver}")
    has_alpha = bool(flags & FLAG_ALPHA)
    lossy = bool(flags & FLAG_LOSSY)
    q = data[off]; off += 1
    plen = struct.unpack_from("<I", data, off)[0]; off += 4

    shape2d = (h, w)
    nchan = 4 if has_alpha else 3
    planes = []
    for ci in range(nchan):
        marker = data[off]; off += 1
        if marker == 1:
            # constant channel: single symbol value + count
            const_sym = struct.unpack_from("<I", data, off)[0]; off += 4
            symcount = struct.unpack_from("<I", data, off)[0]; off += 4
            syms = [const_sym] * symcount
        else:
            alsize = struct.unpack_from("<I", data, off)[0]; off += 4
            freqs = list(struct.unpack_from("<%dI" % alsize, data, off)); off += 4 * alsize
            symcount = struct.unpack_from("<I", data, off)[0]; off += 4
            enclen = struct.unpack_from("<I", data, off)[0]; off += 4
            enc = data[off:off + enclen]; off += enclen
            syms = rans_decode_fast(enc, symcount, freqs)
        plane = unpack_channel(syms, shape2d, lossy, q)
        planes.append(plane)

    r2 = planes[0]; g = planes[1]; b2 = planes[2]
    r = r2 + g
    b = b2 + g
    rgb = np.stack([r, g, b], axis=-1).clip(0, 255).astype(np.uint8)
    if has_alpha:
        a = planes[3].clip(0, 255).astype(np.uint8)
        rgba = np.dstack([rgb, a])
        return Image.fromarray(rgba, "RGBA")
    return Image.fromarray(rgb, "RGB")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def cmd_encode(args):
    img = Image.open(args.input)
    t0 = time.time()
    data = encode_image(img, quality=args.quality)
    dt = time.time() - t0
    with open(args.output, "wb") as f:
        f.write(data)
    src = len(img.tobytes())
    print(f"encoded {args.input} -> {args.output}")
    print(f"  {src} bytes raw -> {len(data)} bytes .gonbe  "
          f"({100.0*len(data)/max(src,1):.1f}%)")
    print(f"  time: {dt:.2f}s   mode: {'lossy' if args.quality<100 else 'lossless'}")


def cmd_decode(args):
    with open(args.input, "rb") as f:
        data = f.read()
    t0 = time.time()
    img = decode_image(data)
    dt = time.time() - t0
    img.save(args.output)
    print(f"decoded {args.input} -> {args.output}  ({dt:.2f}s)")


def cmd_info(args):
    with open(args.input, "rb") as f:
        data = f.read()
    magic, ver, flags, w, h, mode = struct.unpack_from(HEADER_FMT, data, 0)
    has_alpha = bool(flags & FLAG_ALPHA)
    lossy = bool(flags & FLAG_LOSSY)
    q = data[HEADER_SIZE]
    plen = struct.unpack_from("<I", data, HEADER_SIZE + 1)[0]
    print(f"GONBE  v{ver}")
    print(f"  size : {w} x {h}")
    print(f"  alpha: {has_alpha}")
    print(f"  mode : {'lossy' if lossy else 'lossless'}  q={q}")
    print(f"  file : {len(data)} bytes  (payload {plen})")


def cmd_bench(args):
    img = Image.open(args.input)
    src_png = None
    import os
    # raw bytes
    raw = len(img.tobytes())
    t0 = time.time()
    data = encode_image(img, quality=args.quality)
    tenc = time.time() - t0
    t0 = time.time()
    img2 = decode_image(data)
    tdec = time.time() - t0
    # compare
    img_c = (img.convert("RGBA") if (img.mode in ("RGBA", "LA")
             or (img.mode == "P" and "transparency" in img.info))
             else img.convert("RGB"))
    a1 = np.array(img_c)
    a2 = np.array(img2)
    if a1.shape != a2.shape:
        print("SHAPE MISMATCH", a1.shape, a2.shape)
        return
    if args.quality >= 100:
        diff = int(np.count_nonzero(a1 != a2))
        print(f"LOSSLESS roundtrip: mismatches = {diff}")
    else:
        mse = float(np.mean((a1.astype(np.float64) - a2.astype(np.float64)) ** 2))
        psnr = 999.0 if mse == 0 else 10 * np.log10(255 * 255 / mse)
        print(f"LOSSY  PSNR = {psnr:.2f} dB   MSE = {mse:.3f}")
    print(f"  raw     : {raw} bytes")
    print(f"  .gonbe  : {len(data)} bytes  ({100.0*len(data)/raw:.1f}% of raw)")
    print(f"  enc {tenc:.2f}s   dec {tdec:.2f}s")


def main():
    ap = argparse.ArgumentParser(description="GONBE image codec")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("encode"); e.add_argument("input"); e.add_argument("output"); e.add_argument("-q", "--quality", type=int, default=100)
    d = sub.add_parser("decode"); d.add_argument("input"); d.add_argument("output")
    i = sub.add_parser("info"); i.add_argument("input")
    b = sub.add_parser("bench"); b.add_argument("input"); b.add_argument("-q", "--quality", type=int, default=100)
    args = ap.parse_args()
    if args.cmd == "encode": cmd_encode(args)
    elif args.cmd == "decode": cmd_decode(args)
    elif args.cmd == "info": cmd_info(args)
    elif args.cmd == "bench": cmd_bench(args)


if __name__ == "__main__":
    main()
