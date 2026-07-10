#!/usr/bin/env python3
"""
Comprehensive end-to-end test suite for the GONBE codec.

Run from the gonbe/ folder:  python test_gonbe.py

Covers:
  1. rANS core (delegates to test_rans.py battery)
  2. Lossless bit-exact roundtrip: random, flat, edge, gradient, tiny, RGBA
  3. Lossy roundtrip: PSNR sanity, monotonic size/quality
  4. Constant-channel optimization (flat alpha / flat color)
  5. Header/CLI: encode -> info -> decode -> compare
  6. Format validation: magic, version, dimensions
"""
import sys
import os
import subprocess
import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gonbe import encode_image, decode_image, quality_to_step, MAGIC, VERSION

passed = 0
failed = 0

def ok(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")

def roundtrip(arr, quality=100, mode=None):
    if mode is None:
        mode = "RGBA" if (arr.ndim == 3 and arr.shape[2] == 4) else "RGB"
    img = Image.fromarray(arr, mode)
    data = encode_image(img, quality=quality)
    img2 = decode_image(data)
    return np.array(img2), data

print("=" * 60)
print("GONBE codec test suite")
print("=" * 60)

# --- 1. rANS core ---
print("\n[1] rANS core isolation")
r = subprocess.run([sys.executable, "test_rans.py"], capture_output=True, text=True,
                   cwd=os.path.dirname(os.path.abspath(__file__)))
out = r.stdout.strip().split("\n")[-1] if r.stdout else "(no output)"
ok("rANS isolation suite (290 cases)", r.returncode == 0, out)

# --- 2. Lossless bit-exact ---
print("\n[2] Lossless bit-exact roundtrip (q=100)")
np.random.seed(2026)

# tiny images
for h, w, c in [(1,1,3), (1,8,3), (8,1,3), (2,2,4), (16,16,3), (16,32,3), (32,16,4)]:
    a = np.random.randint(0, 256, (h, w, c), dtype=np.uint8)
    a2, _ = roundtrip(a, 100)
    ok(f"random {h}x{w}x{c}", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# flat images
for val in [0, 128, 255]:
    a = np.full((32, 32, 3), val, dtype=np.uint8)
    a2, _ = roundtrip(a, 100)
    ok(f"flat {val}", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# flat alpha (constant channel optimization)
a = np.dstack([
    np.full((32,32), 100, np.uint8),
    np.full((32,32), 150, np.uint8),
    np.full((32,32), 200, np.uint8),
    np.full((32,32), 255, np.uint8),
])
a2, _ = roundtrip(a, 100)
ok("RGBA flat alpha=255", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# edge image (sharp transitions)
a = np.zeros((32, 32, 3), dtype=np.uint8)
a[16:, 16:] = 255
a2, _ = roundtrip(a, 100)
ok("sharp edge (quadrants)", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# horizontal gradient (exercises left-neighbor prediction)
a = np.tile(np.arange(0, 256, 8, dtype=np.uint8), (32, 1))
a = np.stack([a]*3, axis=-1)
a2, _ = roundtrip(a, 100)
ok("horizontal gradient", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# vertical gradient (exercises up-neighbor prediction)
a = np.tile(np.arange(0, 256, 8, dtype=np.uint8).reshape(-1, 1), (1, 32))
a = np.stack([a]*3, axis=-1)
a2, _ = roundtrip(a, 100)
ok("vertical gradient", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# single-row image (no up-neighbor)
a = np.random.randint(0, 256, (1, 64, 3), dtype=np.uint8)
a2, _ = roundtrip(a, 100)
ok("single row 1x64", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# single-column image (no left-neighbor after first pixel)
a = np.random.randint(0, 256, (64, 1, 3), dtype=np.uint8)
a2, _ = roundtrip(a, 100)
ok("single column 64x1", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# --- 3. Lossy roundtrip ---
print("\n[3] Lossy roundtrip sanity")
a = np.random.randint(0, 256, (128, 128, 3), dtype=np.uint8)
for q in [90, 80, 50, 30]:
    a2, data = roundtrip(a, q)
    mse = np.mean((a.astype(float) - a2.astype(float)) ** 2)
    psnr = 999.0 if mse == 0 else 10 * np.log10(255*255 / mse)
    ok(f"lossy q={q} PSNR={psnr:.1f}dB", psnr > 15, f"PSNR={psnr:.2f}")

# monotonicity: size should grow as quality drops
print("\n[4] Monotonic size/quality")
np.random.seed(99)
a = np.random.randint(0, 256, (256, 256, 3), dtype=np.uint8)
sizes = []
psnrs = []
for q in [100, 90, 80, 70, 50, 30, 10]:
    a2, data = roundtrip(a, q)
    sizes.append(len(data))
    if q == 100:
        psnrs.append(999.0)
    else:
        mse = np.mean((a.astype(float) - a2.astype(float)) ** 2)
        psnrs.append(10 * np.log10(255*255 / mse) if mse > 0 else 999.0)

# lossy sizes should be <= lossless
ok("lossy q=90 <= lossless", sizes[1] <= sizes[0], f"{sizes[1]} vs {sizes[0]}")
# sizes monotonic non-increasing as q drops (allow small jitter)
mono = all(sizes[i] >= sizes[i+1] for i in range(1, len(sizes)-1))
ok("sizes roughly monotonic", mono, " -> ".join(str(s) for s in sizes))
# PSNR monotonic non-increasing
psnr_mono = all(psnrs[i] >= psnrs[i+1] - 1.0 for i in range(1, len(psnrs)-1))
ok("PSNR roughly monotonic", psnr_mono, " -> ".join(f"{p:.1f}" for p in psnrs))

# --- 4. Constant channel ---
print("\n[5] Constant-channel optimization")
# all-flat: should produce tiny file
a = np.full((64, 64, 3), 128, dtype=np.uint8)
_, data = roundtrip(a, 100)
ok("flat 64x64 tiny file", len(data) < 2000, f"{len(data)} bytes")

# RGBA with constant alpha but varied RGB
a = np.random.randint(0, 256, (64, 64, 4), dtype=np.uint8)
a[..., 3] = 255  # constant alpha
a2, data = roundtrip(a, 100)
ok("RGBA const-alpha bit-exact", np.array_equal(a, a2), f"{int((a!=a2).sum())} mismatches")

# --- 5. Format validation ---
print("\n[6] Format validation")
a = np.random.randint(0, 256, (16, 16, 3), dtype=np.uint8)
data = encode_image(Image.fromarray(a, "RGB"), 100)
ok("magic bytes", data[:5] == MAGIC, repr(data[:5]))
ok("version byte", data[5] == VERSION, str(data[5]))
import struct
from gonbe import HEADER_FMT, HEADER_SIZE
magic, ver, flags, w, h, mode = struct.unpack_from(HEADER_FMT, data, 0)
ok("header dims", w == 16 and h == 16, f"{w}x{h}")
ok("header size", HEADER_SIZE == struct.calcsize(HEADER_FMT), f"{HEADER_SIZE}")

# reject bad magic
try:
    decode_image(b"FAKE" + data[4:])
    ok("reject bad magic", False, "no exception")
except (ValueError, struct.error):
    ok("reject bad magic", True)

# --- 6. Quality step curve ---
print("\n[7] Quality step curve")
steps = [quality_to_step(q) for q in range(1, 101)]
ok("q=100 -> step=1", quality_to_step(100) == 1)
ok("q=1 -> step=64", quality_to_step(1) == 64)
ok("monotonic (step grows as q falls)", all(steps[i] >= steps[i+1] for i in range(len(steps)-1)))

# --- Summary ---
print("\n" + "=" * 60)
print(f"Results: {passed} passed, {failed} failed, {passed+failed} total")
print("=" * 60)
sys.exit(1 if failed else 0)
