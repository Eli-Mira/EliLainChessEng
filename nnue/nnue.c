/* Tiny NNUE inference core.
 *
 * Layer 1 is the "feature transformer": a sparse input (active piece-
 * square features) times a dense weight matrix, followed by ReLU. In a
 * full NNUE this layer is what gets updated incrementally when a piece
 * moves; here the whole accumulator is recomputed per call, which is
 * cheap at this size and much simpler to verify.
 *
 * Exposed to Python via ctypes:
 *   nnue_create(input, hidden) -> handle
 *   nnue_set_weights(handle, w1, b1, w2, b2)
 *   nnue_eval(handle, features, count) -> float
 *   nnue_free(handle)
 */

#include <stdlib.h>
#include <string.h>

typedef struct {
    int input;
    int hidden;
    float *w1; /* hidden x input, row-major */
    float *b1;
    float *w2;
    float b2;
} Nnue;

void nnue_free(Nnue *net) {
    if (!net) {
        return;
    }
    free(net->w1);
    free(net->b1);
    free(net->w2);
    free(net);
}

Nnue *nnue_create(int input, int hidden) {
    Nnue *net = calloc(1, sizeof(Nnue));
    if (!net) {
        return NULL;
    }
    net->input = input;
    net->hidden = hidden;
    net->w1 = calloc((size_t)hidden * input, sizeof(float));
    net->b1 = calloc(hidden, sizeof(float));
    net->w2 = calloc(hidden, sizeof(float));
    if (!net->w1 || !net->b1 || !net->w2) {
        nnue_free(net);
        return NULL;
    }
    return net;
}

void nnue_set_weights(Nnue *net, const float *w1, const float *b1,
                      const float *w2, float b2) {
    memcpy(net->w1, w1, (size_t)net->hidden * net->input * sizeof(float));
    memcpy(net->b1, b1, net->hidden * sizeof(float));
    memcpy(net->w2, w2, net->hidden * sizeof(float));
    net->b2 = b2;
}

float nnue_eval(const Nnue *net, const int *features, int count) {
    float out = net->b2;
    for (int h = 0; h < net->hidden; h++) {
        const float *row = net->w1 + (size_t)h * net->input;
        float acc = net->b1[h];
        for (int i = 0; i < count; i++) {
            acc += row[features[i]];
        }
        if (acc > 0.0f) {
            out += net->w2[h] * acc;
        }
    }
    return out;
}
