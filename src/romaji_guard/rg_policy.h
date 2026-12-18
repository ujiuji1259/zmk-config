/*
 * 送信制御: キーイベントを順番どおりに預かり、HMM の判定が確定した英字から順に流す。
 * 流す英字のラベルが今の IME のモードと違えば、先にかな / 英数キーを差し込む。
 *
 * ZMK に依存しない純粋な C。実際のイベントの保持・送信は呼び出し側 (romaji_guard.c) が持ち、
 * ここは「何をどの順で出すか」だけを emit コールバックで伝える。
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "rg_hmm.h"

#define RG_QUEUE_LEN 64 /* 辞書の単語の途中は長く待つので、押下と離上を合わせて余裕を持たせる */

enum rg_ev_kind {
    RG_EV_ALPHA,     /* 英字・'-' の押下。HMM で判定する */
    RG_EV_DELIM,     /* Space・句読点・数字・BS などの押下。単語の区切り */
    RG_EV_BOUNDARY,  /* Enter・Tab・Esc・矢印・Cmd/Ctrl/Alt 付きの押下。文脈が切れる */
    RG_EV_LANG_KANA, /* ユーザー自身が押したかなキー */
    RG_EV_LANG_EISU, /* ユーザー自身が押した英数キー */
    RG_EV_PASSIVE,   /* キーを離したイベント・修飾キーなど。順番だけ守って流す */
};

enum rg_op {
    RG_OP_PASS,     /* 預かっているイベントを古い順に 1 つ流す */
    RG_OP_TAP_KANA, /* かなキーを差し込む */
    RG_OP_TAP_EISU, /* 英数キーを差し込む */
};

enum rg_mode {
    RG_MODE_UNKNOWN,
    RG_MODE_EISU,
    RG_MODE_KANA,
};

typedef void (*rg_emit_fn)(void *ctx, enum rg_op op);

struct rg_policy {
    struct rg_decoder dec;
    enum rg_mode mode;
    bool manual; /* ユーザーが手動でかな/英数を押した。次の区切りまで自動で切り替えない */
    uint8_t kinds[RG_QUEUE_LEN];
    uint8_t labels[RG_QUEUE_LEN];
    uint8_t head, len;
    rg_emit_fn emit;
    void *ctx;
};

void rg_policy_init(struct rg_policy *p, uint8_t lag, int32_t margin, rg_emit_fn emit, void *ctx);

/* 預かれる空きがあるか。無ければ呼び出し側はイベントを預けずに素通しする */
bool rg_policy_has_room(const struct rg_policy *p);

/* イベントを 1 つ預ける (呼び出し側は先にイベントを自分のキューに積んでおく)。
 * 確定したものは emit でその場で流れる。 */
void rg_policy_event(struct rg_policy *p, enum rg_ev_kind kind, uint8_t sym, bool upper);

/* 文脈を切る (しばらく打鍵がなかったとき・保留が長引いたとき)。未確定の英字を全部確定して流す */
void rg_policy_break(struct rg_policy *p);

/* 判定待ちで預かっている英字があるか */
bool rg_policy_holding(const struct rg_policy *p);

/* 今の IME のモードが分からなくなったとき (機能のオン/オフ、接続先の切り替えなど) */
static inline void rg_policy_forget_mode(struct rg_policy *p) { p->mode = RG_MODE_UNKNOWN; }
