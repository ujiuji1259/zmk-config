/*
 * 英語 / ローマ字の 2 状態 HMM を 1 文字ずつ進める固定遅延 Viterbi。
 * ZMK に依存しない純粋な C。tools/romaji-guard/table_model.py の Decoder と同じ結果を返す。
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

struct rg_beam {
    int32_t cost;
    uint8_t ctx[3];  /* 今の区間の直近 3 記号 (足りない分は BOS) */
    uint32_t labels; /* bit i = i 文字前のラベル (1 = J) */
};

struct rg_decoder {
    struct rg_beam beams[2];
    uint32_t n;      /* 受け取った文字数 */
    uint32_t nfixed; /* 確定した文字数 */
    uint32_t fixed;  /* 確定済みラベル (bit i = nfixed-1-i 文字目) */
    uint8_t lag;     /* 確定までに待つ最大文字数 */
    int32_t margin;  /* 早期確定のコスト差。負なら早期確定しない */
};

void rg_decoder_init(struct rg_decoder *d, uint8_t lag, int32_t margin);
void rg_decoder_reset(struct rg_decoder *d);

/* 1 文字進める。新たに確定したラベル (RG_LANG_E / RG_LANG_J) を古い順に out へ書き、個数を返す。 */
int rg_decoder_push(struct rg_decoder *d, uint8_t sym, bool upper, uint8_t *out, int max);

/* 区間の終わり。未確定の文字を全部確定して返し、状態をリセットする。 */
int rg_decoder_flush(struct rg_decoder *d, uint8_t *out, int max);

/* 未確定の文字数 */
static inline uint32_t rg_decoder_pending(const struct rg_decoder *d) { return d->n - d->nfixed; }
