/*
 * rg_policy の振る舞いテスト。キー入力の列を流し込み、
 * 「出ていく順番」と「差し込まれたかな/英数キー」を文字列にして期待値と比べる。
 *
 * 入力の記法: 英字・'-' = 英字キー (大文字は Shift 付き)、' ' = Space (区切り)、'\n' = Enter (境界)、
 *             '{' = ユーザーが押したかなキー、'}' = ユーザーが押した英数キー
 * 出力の記法: 流れたキーはそのまま、差し込まれたキーは [かな] / [英数]
 * どのキーも押下と離す (PASSIVE) の 2 イベントとして流し込む。離すイベントは出力に出さない。
 */

#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "rg_policy.h"

struct harness {
    char queue[256]; /* 預けたイベント (離すイベントは '\0') */
    int head, tail;
    char out[1024];
};

static void on_emit(void *ctx, enum rg_op op) {
    struct harness *h = ctx;
    switch (op) {
    case RG_OP_PASS: {
        char c = h->queue[h->head++];
        if (c) {
            size_t n = strlen(h->out);
            h->out[n] = c == '\n' ? '|' : c;
            h->out[n + 1] = '\0';
        }
        break;
    }
    case RG_OP_TAP_KANA:
        strcat(h->out, "[かな]");
        break;
    case RG_OP_TAP_EISU:
        strcat(h->out, "[英数]");
        break;
    }
}

static void put(struct rg_policy *p, struct harness *h, char c, enum rg_ev_kind kind, uint8_t sym,
                bool upper) {
    h->queue[h->tail++] = c;
    rg_policy_event(p, kind, sym, upper);
    h->queue[h->tail++] = '\0';
    rg_policy_event(p, RG_EV_PASSIVE, 0, false);
}

static const char *run(const char *input) {
    static struct harness h;
    struct rg_policy p;
    memset(&h, 0, sizeof(h));
    rg_policy_init(&p, 3, 48, on_emit, &h);
    for (const char *c = input; *c; c++) {
        if (isalpha((unsigned char)*c)) {
            put(&p, &h, *c, RG_EV_ALPHA, (uint8_t)(tolower((unsigned char)*c) - 'a' + 1),
                isupper((unsigned char)*c));
        } else if (*c == '-') {
            put(&p, &h, *c, RG_EV_ALPHA, 27, false);
        } else if (*c == '\n') {
            put(&p, &h, *c, RG_EV_BOUNDARY, 0, false);
        } else if (*c == '{') {
            put(&p, &h, *c, RG_EV_LANG_KANA, 0, false);
        } else if (*c == '}') {
            put(&p, &h, *c, RG_EV_LANG_EISU, 0, false);
        } else {
            put(&p, &h, *c, RG_EV_DELIM, 0, false);
        }
    }
    rg_policy_break(&p);
    return h.out;
}

static int fails;

static void expect(const char *input, const char *want) {
    const char *got = run(input);
    if (strcmp(got, want) != 0) {
        printf("FAIL %s\n  want %s\n  got  %s\n", input, want, got);
        fails++;
    }
}

int main(void) {
    /* 英語 → 日本語: 英語を英数で流し、助詞の手前でかなに切り替える */
    expect("Dockernoime-jiwotsukuru", "[英数]Docker[かな]noime-jiwotsukuru");
    /* 日本語 → 英語 → 日本語 */
    expect("konoPRwodasu", "[かな]kono[英数]PR[かな]wodasu");
    /* 同じモードが続く間は差し込まない */
    expect("kyouhaiitenki desune", "[かな]kyouhaiitenki desune");
    /* ユーザーが自分でかな/英数を押したら、次の区切りまで自動で切り替えない */
    expect("}docker {no", "}docker {no");
    expect("}docker {no imeji", "}docker {no imeji");
    /* 区切りの後は自動に戻る */
    expect("}abc Reactde", "}abc React[かな]de");
    /* Enter の後も文脈がリセットされる */
    expect("Docker\nkonnichiha", "[英数]Docker|[かな]konnichiha");
    /* 辞書の英単語は、ローマ字としても読める綴りでも英語にする (単語を打ち切るまで確定を待つ) */
    expect("kubernetesnokurasuta", "[英数]kubernetes[かな]nokurasuta");
    expect("pytorchdegakusyuusuru", "[英数]pytorch[かな]degakusyuusuru");
    /* 辞書の単語の頭と同じ綴りの日本語は日本語のまま */
    expect("kubetsusuru", "[かな]kubetsusuru");
    /* 預けられる数を超えても順番が崩れない */
    expect("watashinonamaehayamadatarouDesuyoroshikuonegaishimasu",
           "[かな]watashinonamaehayamadatarou[英数]Desu[かな]yoroshikuonegaishimasu");

    printf("%s (%d failures)\n", fails ? "NG" : "OK", fails);
    return fails != 0;
}
