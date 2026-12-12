/*
 * tools/romaji-guard/table_model.py の Decoder を整数演算のまま移植したもの。
 * 挙動を変えたら両方を直し、tests/romaji_guard のゴールデンテストで一致を確認すること。
 */

#include "rg_hmm.h"
#include "rg_model.h"

#define RG_N 4
#define RG_INF (1 << 30)
#define RG_WINDOW 32

static int find(const uint32_t *keys, uint32_t count, uint32_t key) {
    uint32_t lo = 0, hi = count;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2;
        if (keys[mid] < key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return (lo < count && keys[lo] == key) ? (int)lo : -1;
}

static uint32_t make_key(uint8_t lang, const uint8_t *h, int k, uint8_t c) {
    uint32_t key = (uint32_t)lang << 23 | (uint32_t)k << 20;
    for (int i = 0; i < k; i++) {
        key |= (uint32_t)h[i] << (5 * (i + 1));
    }
    return key | c;
}

/* 文脈 ctx (直近 3 記号) の後に記号 c が来るコスト。長い文脈から順に探し、無ければバックオフする。 */
static int32_t lm_cost(uint8_t lang, const uint8_t ctx[3], uint8_t c) {
    int32_t acc = 0;
    for (int k = RG_N - 1; k >= 0; k--) {
        const uint8_t *h = &ctx[RG_N - 1 - k];
        int i = find(rg_ngram_keys, rg_ngram_count, make_key(lang, h, k, c));
        if (i >= 0) {
            return acc + rg_ngram_cost[i];
        }
        i = find(rg_backoff_keys, rg_backoff_count, make_key(lang, h, k, 31));
        if (i >= 0) {
            acc += rg_backoff_cost[i];
        }
    }
    return acc + rg_uniform_cost[lang];
}

static int32_t emit(uint8_t lang, const uint8_t ctx[3], uint8_t c, bool upper) {
    return lm_cost(lang, ctx, c) + rg_case_cost[lang][upper ? 1 : 0];
}

void rg_decoder_reset(struct rg_decoder *d) {
    for (int i = 0; i < 2; i++) {
        d->beams[i] = (struct rg_beam){.cost = RG_INF};
    }
    d->n = 0;
    d->nfixed = 0;
    d->fixed = 0;
}

void rg_decoder_init(struct rg_decoder *d, uint8_t lag, int32_t margin) {
    d->lag = lag;
    d->margin = margin;
    rg_decoder_reset(d);
}

/* 新しいパス (bit0 = 今の文字) が確定済みラベルと矛盾しないか */
static bool consistent(const struct rg_decoder *d, uint32_t labels) {
    uint32_t start = d->n + 1 > RG_WINDOW ? d->n + 1 - RG_WINDOW : 0;
    for (uint32_t pos = start; pos < d->nfixed; pos++) {
        uint32_t path = (labels >> (d->n - pos)) & 1;
        uint32_t fixed = (d->fixed >> (d->nfixed - 1 - pos)) & 1;
        if (path != fixed) {
            return false;
        }
    }
    return true;
}

static uint8_t label_at(const struct rg_decoder *d, const struct rg_beam *b, uint32_t pos) {
    return (b->labels >> (d->n - 1 - pos)) & 1;
}

static uint8_t fix(struct rg_decoder *d, uint8_t lab) {
    d->fixed = (d->fixed << 1) | lab;
    d->nfixed++;
    return lab;
}

static int decide(struct rg_decoder *d, uint8_t *out, int max) {
    int cnt = 0;
    const struct rg_beam *best = d->beams[0].cost <= d->beams[1].cost ? &d->beams[0] : &d->beams[1];
    while (d->nfixed < d->n && cnt < max) {
        uint32_t pos = d->nfixed;
        if (d->n - pos > d->lag) {
            out[cnt++] = fix(d, label_at(d, best, pos));
            continue;
        }
        if (d->margin >= 0) {
            int seen = -1;
            bool agree = true;
            for (int i = 0; i < 2; i++) {
                const struct rg_beam *b = &d->beams[i];
                if (b->cost - best->cost > d->margin) {
                    continue;
                }
                int lab = label_at(d, b, pos);
                if (seen >= 0 && seen != lab) {
                    agree = false;
                }
                seen = lab;
            }
            if (agree && seen >= 0) {
                out[cnt++] = fix(d, (uint8_t)seen);
                continue;
            }
        }
        break;
    }
    return cnt;
}

int rg_decoder_push(struct rg_decoder *d, uint8_t sym, bool upper, uint8_t *out, int max) {
    static const uint8_t bos[3] = {RG_SYM_BOS, RG_SYM_BOS, RG_SYM_BOS};
    struct rg_beam next[2];

    for (uint8_t li = 0; li < 2; li++) {
        struct rg_beam best = {.cost = RG_INF};
        if (d->n == 0) {
            best.cost = rg_start_cost[li] + emit(li, bos, sym, upper);
            best.ctx[0] = RG_SYM_BOS;
            best.ctx[1] = RG_SYM_BOS;
            best.ctx[2] = sym;
            best.labels = li;
        } else {
            /* 同じ状態からの遷移を先に見る (同点なら同じ状態を優先) */
            const uint8_t order[2] = {li, (uint8_t)(1 - li)};
            for (int j = 0; j < 2; j++) {
                uint8_t pi = order[j];
                const struct rg_beam *pb = &d->beams[pi];
                if (pb->cost >= RG_INF) {
                    continue;
                }
                struct rg_beam cand;
                if (pi == li) {
                    cand.cost = pb->cost + emit(li, pb->ctx, sym, upper);
                    cand.ctx[0] = pb->ctx[1];
                    cand.ctx[1] = pb->ctx[2];
                } else {
                    cand.cost = pb->cost + lm_cost(pi, pb->ctx, RG_SYM_EOS) + rg_switch_cost +
                                emit(li, bos, sym, upper);
                    cand.ctx[0] = RG_SYM_BOS;
                    cand.ctx[1] = RG_SYM_BOS;
                }
                cand.ctx[2] = sym;
                cand.labels = (pb->labels << 1) | li;
                if (cand.cost < best.cost && consistent(d, cand.labels)) {
                    best = cand;
                }
            }
        }
        next[li] = best;
    }

    /* コストが積み上がって溢れないよう、最良のビームを 0 に揃える */
    int32_t low = next[0].cost < next[1].cost ? next[0].cost : next[1].cost;
    for (int i = 0; i < 2; i++) {
        if (next[i].cost < RG_INF) {
            next[i].cost -= low;
        }
        d->beams[i] = next[i];
    }
    d->n++;
    return decide(d, out, max);
}

int rg_decoder_flush(struct rg_decoder *d, uint8_t *out, int max) {
    if (d->n == 0) {
        return 0;
    }
    int32_t fin[2];
    for (uint8_t li = 0; li < 2; li++) {
        const struct rg_beam *b = &d->beams[li];
        fin[li] = b->cost < RG_INF ? b->cost + lm_cost(li, b->ctx, RG_SYM_EOS) : RG_INF;
    }
    const struct rg_beam *best = fin[0] <= fin[1] ? &d->beams[0] : &d->beams[1];
    int cnt = 0;
    while (d->nfixed < d->n && cnt < max) {
        out[cnt++] = fix(d, label_at(d, best, d->nfixed));
    }
    rg_decoder_reset(d);
    return cnt;
}
