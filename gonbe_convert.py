"""
GONBE converter - thin CLI wrapper around the gonbe codec.

Usage:
  python gonbe_convert.py encode  input.png  output.gonbe  [-q QUALITY]
  python gonbe_convert.py decode  input.gonbe  output.png
  python gonbe_convert.py info    input.gonbe
  python gonbe_convert.py bench   input.png   [-q QUALITY]

Quality: 1-100. Default 100 (lossless). Below 100 = lossy.
  q=100 : lossless (bit-exact roundtrip)
  q=90  : near-lossless (~50 dB PSNR)
  q=80  : high quality (~44 dB PSNR)
  q=50  : medium quality (~31 dB PSNR)
  q=30  : low quality (~25 dB PSNR)

Format: .gonbe
  Container : "GONBE" magic + header (version, flags, width, height, mode)
  Color TF  : subtract-green (reversible, decorrelates RGB)
  Predictor : MED (Median Edge Detection, LOCO-I) per channel
  Entropy   : rANS (range Asymmetric Numeral Systems, static per-channel model)
  Lossy     : closed-loop DPCM with dead-zone quantization
"""
import sys
import os
import importlib.util

# Import the codec module (gonbe.py) regardless of CWD. We load it directly
# from this file's directory so `from gonbe import ...` works whether the
# user runs us from inside gonbe/, from the parent, or from anywhere.
_codec_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gonbe.py")
_spec = importlib.util.spec_from_file_location("gonbe", _codec_path)
_gonbe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gonbe)

main = _gonbe.main

if __name__ == "__main__":
    main()
