/*
 * tools/romaji-guard/table_model.py の Decoder を整数演算のまま移植したもの。
 * 挙動を変えたら両方を直し、tests/romaji_guard のゴールデンテストで一致を確認すること。
 */

#include "rg_hmm.h"
#include "rg_model.h"

#define RG_N 4
#define RG_INF (1 << 30)
#define ST_E 0
#define ST_J 1
#define ST_D 2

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

static const uint8_t bos[3] = {RG_SYM_BOS, RG_SYM_BOS, RG_SYM_BOS};

/* トライ木: ノード node から文字 c で進んだ先。無ければ -1 */
static int dict_child(uint16_t node, uint8_t c) {
    int i = find(rg_dict_edge_keys, rg_dict_edge_count, (uint32_t)node << 5 | c);
    return i >= 0 ? rg_dict_edge_child[i] : -1;
}

static bool dict_terminal(uint16_t node) { return (rg_dict_terminal[node >> 3] >> (node & 7)) & 1; }

/* 単語を打ち切っていれば付くボーナス */
static int32_t word_bonus(uint16_t node, uint8_t depth) {
    return dict_terminal(node) ? (int32_t)rg_dict_bonus * depth : 0;
}

static bool ends_word(const struct rg_beam *b) { return b->cost < RG_INF && dict_terminal(b->node); }

void rg_decoder_reset(struct rg_decoder *d) {
    for (int i = 0; i < 3; i++) {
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

/* 候補を 1 つ試し、今までの最良より良ければ置き換える (同点なら先に試したものが残る) */
static void try_cand(const struct rg_decoder *d, struct rg_beam *best, int32_t cost,
                     const struct rg_beam *prev, bool keep_ctx, uint8_t c, uint8_t lab,
                     uint16_t node, uint8_t depth) {
    if (cost >= best->cost) {
        return;
    }
    uint32_t labels = (prev->labels << 1) | lab;
    if (!consistent(d, labels)) {
        return;
    }
    best->cost = cost;
    best->labels = labels;
    best->node = node;
    best->depth = depth;
    if (keep_ctx) {
        best->ctx[0] = prev->ctx[1];
        best->ctx[1] = prev->ctx[2];
    } else {
        best->ctx[0] = RG_SYM_BOS;
        best->ctx[1] = RG_SYM_BOS;
    }
    best->ctx[2] = c;
}

/* 区間を閉じて言語 to の新しい区間を始めるコスト (EOS + 切り替え + 区間の最初の文字) */
static int32_t switch_cost(uint8_t from, const struct rg_beam *pb, uint8_t to, uint8_t c, bool up) {
    return pb->cost + lm_cost(from, pb->ctx, RG_SYM_EOS) + rg_switch_cost + emit(to, bos, c, up);
}

static struct rg_beam next_beam(const struct rg_decoder *d, uint8_t st, uint8_t c, bool up) {
    const struct rg_beam *bE = &d->beams[ST_E], *bJ = &d->beams[ST_J], *bD = &d->beams[ST_D];
    struct rg_beam best = {.cost = RG_INF};

    if (d->n == 0) {
        if (st == ST_D) {
            int ch = dict_child(0, c);
            if (ch >= 0) {
                best.cost = rg_start_cost[RG_LANG_E] + emit(RG_LANG_E, bos, c, up) -
                            word_bonus((uint16_t)ch, 1);
                best.node = (uint16_t)ch;
                best.depth = 1;
            }
        } else {
            best.cost = rg_start_cost[st] + emit(st, bos, c, up);
            best.labels = st == ST_J ? 1 : 0;
        }
        if (best.cost < RG_INF) {
            best.ctx[0] = RG_SYM_BOS;
            best.ctx[1] = RG_SYM_BOS;
            best.ctx[2] = c;
        }
        return best;
    }

    switch (st) {
    case ST_E:
        if (bE->cost < RG_INF) {
            try_cand(d, &best, bE->cost + emit(RG_LANG_E, bE->ctx, c, up), bE, true, c, 0, 0, 0);
        }
        if (bJ->cost < RG_INF) {
            try_cand(d, &best, switch_cost(RG_LANG_J, bJ, RG_LANG_E, c, up), bJ, false, c, 0, 0, 0);
        }
        if (ends_word(bD)) { /* 辞書の単語に続けて英語 */
            try_cand(d, &best, bD->cost + emit(RG_LANG_E, bD->ctx, c, up), bD, true, c, 0, 0, 0);
        }
        break;
    case ST_J:
        if (bJ->cost < RG_INF) {
            try_cand(d, &best, bJ->cost + emit(RG_LANG_J, bJ->ctx, c, up), bJ, true, c, 1, 0, 0);
        }
        if (bE->cost < RG_INF) {
            try_cand(d, &best, switch_cost(RG_LANG_E, bE, RG_LANG_J, c, up), bE, false, c, 1, 0, 0);
        }
        if (ends_word(bD)) {
            try_cand(d, &best, switch_cost(RG_LANG_E, bD, RG_LANG_J, c, up), bD, false, c, 1, 0, 0);
        }
        break;
    default: {
        if (bD->cost < RG_INF) { /* 単語の続き (打ち切っていたなら付けていたボーナスを戻す) */
            int ch = dict_child(bD->node, c);
            if (ch >= 0) {
                int32_t raw = bD->cost + word_bonus(bD->node, bD->depth);
                uint8_t depth = bD->depth + 1;
                try_cand(d, &best,
                         raw + emit(RG_LANG_E, bD->ctx, c, up) - word_bonus((uint16_t)ch, depth),
                         bD, true, c, 0, (uint16_t)ch, depth);
            }
        }
        int ch = dict_child(0, c); /* 新しい単語を始める */
        if (ch >= 0) {
            int32_t first = word_bonus((uint16_t)ch, 1);
            if (ends_word(bD)) {
                try_cand(d, &best, bD->cost + emit(RG_LANG_E, bD->ctx, c, up) - first, bD, true,
                         c, 0, (uint16_t)ch, 1);
            }
            if (bE->cost < RG_INF) {
                try_cand(d, &best, bE->cost + emit(RG_LANG_E, bE->ctx, c, up) - first, bE, true,
                         c, 0, (uint16_t)ch, 1);
            }
            if (bJ->cost < RG_INF) {
                try_cand(d, &best, switch_cost(RG_LANG_J, bJ, RG_LANG_E, c, up) - first, bJ,
                         false, c, 0, (uint16_t)ch, 1);
            }
        }
        break;
    }
    }
    return best;
}

static uint8_t label_at(const struct rg_decoder *d, const struct rg_beam *b, uint32_t pos) {
    return (b->labels >> (d->n - 1 - pos)) & 1;
}

static uint8_t fix(struct rg_decoder *d, uint8_t lab) {
    d->fixed = (d->fixed << 1) | lab;
    d->nfixed++;
    return lab;
}

/* 判断に使うコスト。D が単語の途中なら、最短で打ち切れたときのボーナスを先取りする */
static int32_t hope(const struct rg_beam *b, int st) {
    if (st == ST_D && b->cost < RG_INF && !dict_terminal(b->node)) {
        if (b->depth < rg_dict_hold_depth) {
            return RG_INF; /* 単語の頭 1, 2 文字だけでは待たない (日本語を打っているときの遅れを抑える) */
        }
        return b->cost - (int32_t)rg_dict_bonus * (b->depth + rg_dict_min_len[b->node]);
    }
    return b->cost;
}

static int decide(struct rg_decoder *d, uint8_t *out, int max) {
    int cnt = 0;
    const struct rg_beam *best = &d->beams[0];
    for (int i = 1; i < 3; i++) { /* 同点なら E, J, D の順 */
        if (d->beams[i].cost < best->cost) {
            best = &d->beams[i];
        }
    }
    int32_t h[3];
    for (int i = 0; i < 3; i++) {
        h[i] = hope(&d->beams[i], i);
    }
    /* 辞書の単語の途中で、打ち切れば最良になり得るなら、その単語の文字は確定を待つ */
    const struct rg_beam *bD = &d->beams[ST_D];
    uint32_t word_start =
        (h[ST_D] <= best->cost && h[ST_D] != bD->cost) ? d->n - bD->depth : d->n;

    while (d->nfixed < d->n && cnt < max) {
        uint32_t pos = d->nfixed;
        if (d->n - pos > d->lag && (pos < word_start || d->n - pos >= RG_MAX_HOLD)) {
            out[cnt++] = fix(d, label_at(d, best, pos));
            continue;
        }
        if (d->margin >= 0) {
            int seen = -1;
            bool agree = true;
            for (int i = 0; i < 3; i++) {
                const struct rg_beam *b = &d->beams[i];
                if (b->cost >= RG_INF || h[i] - best->cost > d->margin) {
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
    struct rg_beam next[3];
    for (uint8_t st = 0; st < 3; st++) {
        next[st] = next_beam(d, st, sym, upper);
    }

    /* コストが積み上がって溢れないよう、最良のビームを 0 に揃える */
    int32_t low = next[0].cost;
    for (int i = 1; i < 3; i++) {
        if (next[i].cost < low) {
            low = next[i].cost;
        }
    }
    for (int i = 0; i < 3; i++) {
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
    /* D は単語を打ち切っているときだけ候補になる */
    int bi = -1;
    int32_t bfin = RG_INF;
    for (int i = 0; i < 3; i++) {
        const struct rg_beam *b = &d->beams[i];
        if (b->cost >= RG_INF || (i == ST_D && !dict_terminal(b->node))) {
            continue;
        }
        int32_t fin = b->cost + lm_cost(i == ST_J ? RG_LANG_J : RG_LANG_E, b->ctx, RG_SYM_EOS);
        if (bi < 0 || fin < bfin) {
            bi = i;
            bfin = fin;
        }
    }
    const struct rg_beam *best = &d->beams[bi < 0 ? 0 : bi];
    int cnt = 0;
    while (d->nfixed < d->n && cnt < max) {
        out[cnt++] = fix(d, label_at(d, best, d->nfixed));
    }
    rg_decoder_reset(d);
    return cnt;
}
