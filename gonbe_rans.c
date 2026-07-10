/* gonbe_rans.c — fast rANS decoder in C.
   Compiled at runtime by gonbe.py via gcc.

   IMPORTANT: slot and c are uint16_t because symbols can exceed 255
   (subtract-green R-G residuals + zigzag can map to ~1020). */

#include <stdint.h>
#include <stdlib.h>

#define RANS_L (1u << 23)
#define RANS_M_BITS 16
#define RANS_M (1u << RANS_M_BITS)
#define RANS_MASK (RANS_M - 1)

void rans_decode_c(const uint8_t *data, int data_len, int count,
                   const uint32_t *freqs, int alphabet_size,
                   int32_t *out) {
    /* build cumulative starts */
    uint32_t *starts = (uint32_t *)malloc(alphabet_size * sizeof(uint32_t));
    uint32_t s = 0;
    for (int i = 0; i < alphabet_size; i++) {
        starts[i] = s;
        s += freqs[i];
    }

    /* build slot lookup table — uint16_t, loop-assigned (no memset) */
    uint16_t *slot = (uint16_t *)malloc(RANS_M * sizeof(uint16_t));
    for (int sym = 0; sym < alphabet_size; sym++) {
        for (uint32_t v = starts[sym]; v < starts[sym] + freqs[sym]; v++) {
            slot[v] = (uint16_t)sym;
        }
    }

    /* read 4-byte state from END of data */
    int pos = data_len;
    uint32_t x = 0;
    for (int i = 0; i < 4; i++) {
        pos--;
        x = (x << 8) | data[pos];
    }

    /* decode symbols */
    for (int i = 0; i < count; i++) {
        uint32_t s_val = x & RANS_MASK;
        uint16_t c = slot[s_val];
        uint32_t f = freqs[c];
        x = f * (x >> RANS_M_BITS) + (x & RANS_MASK) - starts[c];
        while (x < RANS_L) {
            pos--;
            x = (x << 8) | data[pos];
        }
        out[i] = c;
    }

    free(starts);
    free(slot);
}
