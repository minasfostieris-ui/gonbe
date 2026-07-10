#!/usr/bin/env python3
"""Isolation stress test for the rANS entropy coder in gonbe.py.

Covers the classes of bugs that silently corrupt only some streams:
  - empty stream
  - single symbol
  - all-same symbol (degenerate distribution -> renorm edge)
  - each of 256 values alone (every symbol exercises its own slot)
  - all-zeros / all-255
  - long random streams of varied distributions
  - streams whose length crosses the renorm boundary many times
  - adversarial: symbols drawn from a skewed distribution

Asserts byte-exact (symbol-exact) decode for every case.
"""
import sys
import random
import numpy as np
from gonbe import rans_encode, rans_decode, _normalize_freqs, RANS_M

fails = 0
checks = 0

def check(name, syms, freqs):
    global fails, checks
    checks += 1
    enc = rans_encode(syms, freqs)
    dec = rans_decode(enc, len(syms), freqs)
    if dec != list(syms):
        fails += 1
        # find first mismatch
        for i,(a,b) in enumerate(zip(syms, dec)):
            if a != b:
                print(f"FAIL [{name}] first mismatch at idx {i}: enc={a} dec={b} "
                      f"(len={len(syms)}, enc_bytes={len(enc)})")
                break
        else:
            print(f"FAIL [{name}] length mismatch: enc={len(syms)} dec={len(dec)}")
        return False
    print(f"ok   [{name}]  n={len(syms):>7}  bytes={len(enc):>7}")
    return True

def freqs_from(syms, alphabet=256):
    counts = [0]*alphabet
    for s in syms: counts[s] += 1
    return _normalize_freqs(counts)

def freqs_uniform(alphabet):
    # all nonzero -> uniform
    counts = [1]*alphabet
    return _normalize_freqs(counts)

# 1. empty stream
check("empty", [], freqs_uniform(256))

# 2. single symbol, every value 0..255
for v in range(256):
    if not check(f"single-{v}", [v], freqs_from([v])):
        break

# 3. all-same, long (degenerate: one symbol gets all of M)
check("all-same-0-x1000", [0]*1000, freqs_from([0]*1000))
check("all-same-200-x1000", [200]*1000, freqs_from([200]*1000))

# 4. all-zeros / all-255 over a boundary-ish length
check("all-zero-4096", [0]*4096, freqs_from([0]*4096))
check("all-255-4096", [255]*4096, freqs_from([255]*4096))

# 5. uniform random, various lengths
random.seed(1234)
for n in [2, 3, 7, 16, 100, 1000, 10000, 100000]:
    syms = [random.randint(0,255) for _ in range(n)]
    check(f"uniform-{n}", syms, freqs_from(syms))

# 6. skewed distribution (a few symbols dominate)
for n in [1000, 50000]:
    syms = []
    for _ in range(n):
        r = random.random()
        if r < 0.5: syms.append(10)
        elif r < 0.8: syms.append(20)
        elif r < 0.95: syms.append(30)
        else: syms.append(random.randint(0,255))
    check(f"skewed-{n}", syms, freqs_from(syms))

# 7. two-symbol alphabet (classic renorm stress)
for n in [1, 2, 100, 50000]:
    syms = [random.choice([5,250]) for _ in range(n)]
    check(f"two-sym-{n}", syms, freqs_from(syms, alphabet=256))

# 8. numpy random bytes, big
for n in [200000]:
    syms = np.random.randint(0,256,n).tolist()
    check(f"np-rand-{n}", syms, freqs_from(syms))

# 9. pathological: alternating min/max
check("alt-0-255-10000", [0,255]*5000, freqs_from([0,255]*5000))
# 10. every symbol once, in order, then shuffled
base = list(range(256))
check("all256-once", base, freqs_from(base))
random.shuffle(base)
check("all256-shuffled", base, freqs_from(base))
# repeat the full alphabet many times
check("all256-x100", base*100, freqs_from(base*100))

# 11. lengths around power-of-two renorm boundaries
for n in [255, 256, 257, 511, 512, 513, 1023, 1024, 1025]:
    syms = [random.randint(0,255) for _ in range(n)]
    check(f"boundary-{n}", syms, freqs_from(syms))

# 12. ADVERSARIAL: deliberately non-palindromic renorm sequence.
#    Prepend a run of 0s (small freq relative to dominant symbols) then a run
#    of 255s, so the renorm bytes written at the front differ from those at
#    the back. A byte-order inversion in the decoder would corrupt this.
adv = [0]*2000 + [255]*2000 + [0]*2000
check("adv-nonpalindrome", adv, freqs_from(adv))

# 13. ADVERSARIAL: verify the raw renorm bytes at the two ends of the stream
#    actually differ (otherwise the test above is vacuous), then hard-assert.
from gonbe import rans_encode as _re, rans_decode as _rd, _normalize_freqs as _nf
_syms = [0]*5000 + [255]*5000
# build a proper 256-symbol freq table for this stream
_counts = [0]*256
for s in _syms: _counts[s] += 1
_f = _nf(_counts)
_enc = _re(_syms, _f)
# renorm bytes occupy everything except the final 4-byte flush
_renorm = _enc[:-4]
print(f"  adv-renorm: first bytes={list(_renorm[:4])}  last bytes={list(_renorm[-4:])}  "
      f"distinct_ends={list(_renorm[:4]) != list(_renorm[-4:])}")
assert list(_renorm[:4]) != list(_renorm[-4:]), \
    "vacuous test: renorm bytes are palindromic at the ends"
_dec = _rd(_enc, len(_syms), _f)
assert _dec == _syms, "adversarial non-palindromic renorm roundtrip FAILED"
print("ok   [adv-hard-assert]  non-palindromic renorm byte-exact roundtrip holds")

print(f"\n{'='*50}")
print(f"checks: {checks}   fails: {fails}")
sys.exit(1 if fails else 0)
