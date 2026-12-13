/*
 * rg_hmm.c が Python 版 (tools/romaji-guard/table_model.py) と同じ判定をするかを、
 * export.py が書き出した golden.txt で確認する。PC 上で `make -C tests/romaji_guard` で動かす。
 */

#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "rg_hmm.h"

static void labels_to_str(const uint8_t *labs, int n, char *buf) {
    for (int i = 0; i < n; i++) {
        *buf++ = labs[i] == 0 ? 'E' : 'J';
    }
    *buf = '\0';
}

int main(void) {
    FILE *f = fopen("golden.txt", "r");
    if (!f) {
        perror("golden.txt");
        return 1;
    }
    char line[8192], got[16384];
    int cases = 0, fails = 0;
    struct rg_decoder d;
    while (fgets(line, sizeof(line), f)) {
        line[strcspn(line, "\n")] = '\0';
        char *tab = strchr(line, '\t');
        if (!tab) {
            continue;
        }
        *tab = '\0';
        const char *input = line, *want = tab + 1;

        rg_decoder_init(&d, 3, 48);
        char *p = got;
        uint8_t out[RG_WINDOW];
        for (const char *c = input; *c; c++) {
            uint8_t sym = *c == '-' ? 27 : (uint8_t)(tolower((unsigned char)*c) - 'a' + 1);
            int n = rg_decoder_push(&d, sym, isupper((unsigned char)*c), out, RG_WINDOW);
            labels_to_str(out, n, p);
            p += strlen(p);
            *p++ = '/';
        }
        int n = rg_decoder_flush(&d, out, RG_WINDOW);
        labels_to_str(out, n, p);

        cases++;
        if (strcmp(got, want) != 0) {
            if (fails++ < 5) {
                printf("MISMATCH %s\n  want %s\n  got  %s\n", input, want, got);
            }
        }
    }
    fclose(f);
    printf("%d cases, %d mismatches\n", cases, fails);
    return fails != 0;
}
