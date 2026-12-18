#include "rg_policy.h"
#include "rg_model.h"

#define LABEL_UNDECIDED 0xFF
#define LABEL_KEEP 0xFE /* 自動で切り替えず、今のモードのまま流す */

void rg_policy_init(struct rg_policy *p, uint8_t lag, int32_t margin, rg_emit_fn emit, void *ctx) {
    rg_decoder_init(&p->dec, lag, margin);
    p->mode = RG_MODE_UNKNOWN;
    p->manual = false;
    p->head = 0;
    p->len = 0;
    p->emit = emit;
    p->ctx = ctx;
}

bool rg_policy_has_room(const struct rg_policy *p) { return p->len < RG_QUEUE_LEN; }

bool rg_policy_holding(const struct rg_policy *p) { return rg_decoder_pending(&p->dec) > 0; }

static uint8_t slot(const struct rg_policy *p, uint8_t i) { return (p->head + i) % RG_QUEUE_LEN; }

/* 確定したラベルを、まだラベルの無い英字に古い順に割り当てる */
static void assign(struct rg_policy *p, const uint8_t *labs, int n) {
    int k = 0;
    for (uint8_t i = 0; i < p->len && k < n; i++) {
        uint8_t s = slot(p, i);
        if (p->kinds[s] == RG_EV_ALPHA && p->labels[s] == LABEL_UNDECIDED) {
            p->labels[s] = labs[k++];
        }
    }
}

static void flush_decoder(struct rg_policy *p) {
    uint8_t labs[RG_WINDOW];
    int n = rg_decoder_flush(&p->dec, labs, sizeof(labs));
    assign(p, labs, n);
}

/* 先頭から、流せるものを流す。ラベル未確定の英字に当たったら止まる */
static void drain(struct rg_policy *p) {
    while (p->len > 0) {
        uint8_t s = p->head;
        uint8_t kind = p->kinds[s];
        if (kind == RG_EV_ALPHA) {
            uint8_t lab = p->labels[s];
            if (lab == LABEL_UNDECIDED) {
                return;
            }
            if (lab != LABEL_KEEP) {
                enum rg_mode want = lab == RG_LANG_J ? RG_MODE_KANA : RG_MODE_EISU;
                if (p->mode != want) {
                    p->emit(p->ctx, want == RG_MODE_KANA ? RG_OP_TAP_KANA : RG_OP_TAP_EISU);
                    p->mode = want;
                }
            }
        } else if (kind == RG_EV_LANG_KANA) {
            p->mode = RG_MODE_KANA;
        } else if (kind == RG_EV_LANG_EISU) {
            p->mode = RG_MODE_EISU;
        }
        p->emit(p->ctx, RG_OP_PASS);
        p->head = slot(p, 1);
        p->len--;
    }
}

void rg_policy_event(struct rg_policy *p, enum rg_ev_kind kind, uint8_t sym, bool upper) {
    if (kind != RG_EV_ALPHA && kind != RG_EV_PASSIVE) {
        flush_decoder(p);
    }

    uint8_t s = slot(p, p->len);
    p->kinds[s] = kind;
    p->labels[s] = LABEL_UNDECIDED;
    p->len++;

    switch (kind) {
    case RG_EV_ALPHA:
        if (p->manual) {
            p->labels[s] = LABEL_KEEP;
        } else {
            uint8_t labs[RG_WINDOW];
            int n = rg_decoder_push(&p->dec, sym, upper, labs, sizeof(labs));
            assign(p, labs, n);
        }
        break;
    case RG_EV_DELIM:
    case RG_EV_BOUNDARY:
        p->manual = false;
        break;
    case RG_EV_LANG_KANA:
    case RG_EV_LANG_EISU:
        p->manual = true;
        break;
    case RG_EV_PASSIVE:
        break;
    }

    if (p->len == RG_QUEUE_LEN) {
        /* 預かりきれないので、判定待ちを打ち切って全部流す */
        flush_decoder(p);
    }
    drain(p);
}

void rg_policy_break(struct rg_policy *p) {
    flush_decoder(p);
    drain(p);
}
