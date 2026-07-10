/* gonbe_dpcm.c — hot DPCM loop in C for speed.
   Compiled at runtime by gonbe.py via gcc. */

#include <stdint.h>
#include <stdlib.h>

/* MED predictor: a=left, b=up, c=up-left */
static inline int32_t med_pred(int32_t a, int32_t b, int32_t c) {
    if (c >= (a > b ? a : b)) return (a < b ? a : b);
    if (c <= (a < b ? a : b)) return (a > b ? a : b);
    return a + b - c;
}

/* Closed-loop DPCM encode with dead-zone quantization.
   arr: HxW int32 (input)
   resq: HxW int32 (output quantized residuals)
   recon: HxW int32 (output reconstructed signal)
   h, w: dimensions
   q: quantization step (1 = lossless)
*/
void dpcm_encode_c(const int32_t *arr, int32_t *resq, int32_t *recon,
                   int h, int w, int q) {
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int idx = y * w + x;
            int32_t left = (x > 0) ? recon[idx - 1] : 0;
            int32_t up = (y > 0) ? recon[idx - w] : 0;
            int32_t ul = (x > 0 && y > 0) ? recon[idx - w - 1] : 0;
            int32_t pred = med_pred(left, up, ul);
            int32_t raw = arr[idx] - pred;
            int32_t qv;
            if (q > 1) {
                if (raw > -q && raw < q) {
                    qv = 0;
                } else if (raw >= q) {
                    qv = (raw + (q >> 1)) / q;
                } else {
                    qv = -((-raw + (q >> 1)) / q);
                }
            } else {
                qv = raw;
            }
            recon[idx] = pred + qv * q;
            resq[idx] = qv;
        }
    }
}

/* DPCM decode: reconstruct from residuals.
   res: HxW int32 (dequantized residuals, already multiplied by q if lossy)
   out: HxW int32 (output reconstructed signal)
*/
void dpcm_decode_c(const int32_t *res, int32_t *out, int h, int w) {
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int idx = y * w + x;
            int32_t left = (x > 0) ? out[idx - 1] : 0;
            int32_t up = (y > 0) ? out[idx - w] : 0;
            int32_t ul = (x > 0 && y > 0) ? out[idx - w - 1] : 0;
            int32_t pred = med_pred(left, up, ul);
            out[idx] = pred + res[idx];
        }
    }
}
