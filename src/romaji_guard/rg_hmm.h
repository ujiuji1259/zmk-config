/*
 * 英語 / ローマ字の HMM を 1 文字ずつ進める固定遅延 Viterbi。
 * 状態は E (英語)・J (ローマ字)・D (辞書の英単語をなぞっている。ラベルは E) の 3 つ。
 * ZMK に依存しない純粋な C。tools/romaji-guard/table_model.py の Decoder と同じ結果を返す。
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

#define RG_WINDOW 32   /* ラベル履歴のビット数 */
#define RG_MAX_HOLD 24 /* 辞書の単語の途中でも、これ以上は確定を待たない */

struct rg_beam {
    int32_t cost;
    uint32_t labels; /* bit i = i 文字前のラベル (1 = J) */
    uint16_t node;   /* D のみ: トライ木のノード */
    uint8_t depth;   /* D のみ: 今の単語の何文字目か */
    uint8_t ctx[3];  /* 今の区間の直近 3 記号 (足りない分は BOS) */
};

struct rg_decoder {
    struct rg_beam beams[3]; /* E, J, D */
    uint32_t n;      /* 受け取った文字数 */
    uint32_t nfixed; /* 確定した文字数 */
    uint32_t fixed;  /* 確定済みラベル (bit i = nfixed-1-i 文字目) */
    uint8_t lag;     /* 確定までに待つ最大文字数 */
    int32_t margin;  /* 早期確定のコスト差。負なら早期確定しない */
};

void rg_decoder_init(struct rg_decoder *d, uint8_t lag, int32_t margin);
void rg_decoder_reset(struct rg_decoder *d);

/* 1 文字進める。新たに確定したラベル (RG_LANG_E / RG_LANG_J) を古い順に out へ書き、個数を返す。
 * out には RG_WINDOW 個分の空きを用意する。 */
int rg_decoder_push(struct rg_decoder *d, uint8_t sym, bool upper, uint8_t *out, int max);

/* 区間の終わり。未確定の文字を全部確定して返し、状態をリセットする。 */
int rg_decoder_flush(struct rg_decoder *d, uint8_t *out, int max);

/* 未確定の文字数 */
static inline uint32_t rg_decoder_pending(const struct rg_decoder *d) { return d->n - d->nfixed; }
