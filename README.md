# GONBE — Custom Image Format

A from-scratch image codec with a `.gonbe` file format, GUI converter, and standalone viewer.

## Features

- **Lossless** (q=100): bit-exact roundtrip
- **Lossy** (q=1-99): adjustable quality with dead-zone quantization
- **Color transform**: subtract-green (decorrelates RGB, WebP-style)
- **Predictor**: MED (Median Edge Detection, LOCO-I / JPEG-LS)
- **Entropy coder**: rANS (range Asymmetric Numeral Systems) — from scratch
- **C acceleration**: DPCM + rANS hot loops compiled to DLLs for 4x faster decode

## Performance

On a 4000×2400 RGB image:

| Mode | Encode | Decode | Size |
|------|--------|--------|------|
| Lossless (q=100) | ~3s | ~1.7s | varies |
| Lossy (q=90) | ~3s | ~1.7s | ~50% smaller |

## Usage

### GUI (recommended)

Double-click `GONBE Studio.bat` to open the converter, or `GONBE Viewer.bat` to view images.

Run `register_gonbe.bat` once to associate `.gonbe` files with the viewer — then double-click any `.gonbe` file to open it.

### CLI

```
py gonbe_convert.py encode  input.png  output.gonbe  [-q 90]
py gonbe_convert.py decode  input.gonbe  output.png
py gonbe_convert.py info    input.gonbe
py gonbe_convert.py bench   input.png   [-q 90]
```

### Viewer

```
py gonbe_viewer.py  image.gonbe
```

- Mouse wheel = zoom
- Drag = pan
- Double-click = fit to window

## Requirements

- Python 3.10+
- `pip install pillow numpy flet`
- GCC (for C acceleration — falls back to pure Python without it)

## Files

| File | Description |
|------|-------------|
| `gonbe.py` | The codec (encoder, decoder, rANS, DPCM, CLI) |
| `gonbe_flet.py` | GUI converter (Flet) |
| `gonbe_viewer.py` | Standalone image viewer with zoom/pan |
| `gonbe_convert.py` | CLI converter wrapper |
| `gonbe_dpcm.c` / `.dll` | C-accelerated DPCM loop |
| `gonbe_rans.c` / `.dll` | C-accelerated rANS decoder |
| `test_gonbe.py` | End-to-end test suite (34 tests) |
| `test_rans.py` | rANS isolation stress tests (290 tests) |
| `GONBE Studio.bat` | Launch the converter GUI |
| `GONBE Viewer.bat` | Launch the viewer |
| `register_gonbe.bat` | Associate .gonbe files with the viewer |

## Format Specification

```
Header (12 bytes):
  "GONBE" magic (5)
  version (1)
  flags (1): bit0=alpha, bit1=lossy
  width (2, little-endian uint16)
  height (2, little-endian uint16)
  mode (1): 0=lossless, 1=lossy

Body:
  quantization_step (1 byte)
  payload_length (4 bytes, uint32)
  payload:
    Per channel (3 for RGB, 4 for RGBA):
      marker (1 byte): 0=rANS stream, 1=constant
      If rANS (marker=0):
        alphabet_size (4 bytes, uint32)
        freq_table (alphabet_size × 4 bytes, uint32)
        symbol_count (4 bytes, uint32)
        encoded_length (4 bytes, uint32)
        encoded_data (encoded_length bytes)
      If constant (marker=1):
        symbol_value (4 bytes, uint32)
        symbol_count (4 bytes, uint32)
```

## License

MIT
