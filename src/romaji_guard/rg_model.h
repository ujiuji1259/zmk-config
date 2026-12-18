/*
 * 英語 (E) / ローマ字 (J) 判定用のバックオフ 4-gram 表。
 * 中身は tools/romaji-guard/export.py が生成する rg_model_data.c にある。
 *
 * 記号: 0=BOS, 1..26=a..z, 27='-', 28=EOS
 * キー: lang << 23 | 文脈長 << 20 | 文脈[i] << 5*(i+1) | 文字 (文脈そのもののキーは文字=31)
 * コスト: -log(確率) * 8 を uint8 に丸めたもの
 *
 * 英単語辞書のトライ木は tools/romaji-guard/gen_dict.py が生成する rg_dict_data.c にある (元は words.txt)。
 * ノード 0 が根。辺のキーは 親ノード << 5 | 文字。
 */

#pragma once

#include <stdint.h>

#define RG_SYM_BOS 0
#define RG_SYM_DASH 27
#define RG_SYM_EOS 28
#define RG_LANG_E 0
#define RG_LANG_J 1

extern const uint8_t rg_uniform_cost[2];
extern const uint8_t rg_case_cost[2][2];
extern const uint8_t rg_start_cost[2];
extern const uint8_t rg_switch_cost;

extern const uint32_t rg_ngram_count;
extern const uint32_t rg_ngram_keys[];
extern const uint8_t rg_ngram_cost[];

extern const uint32_t rg_backoff_count;
extern const uint32_t rg_backoff_keys[];
extern const uint8_t rg_backoff_cost[];

extern const uint8_t rg_dict_bonus;      /* 単語を打ち切ったときの 1 文字あたりのボーナス */
extern const uint8_t rg_dict_hold_depth; /* 単語の何文字目から確定を待つか */
extern const uint32_t rg_dict_edge_count;
extern const uint32_t rg_dict_edge_keys[];
extern const uint16_t rg_dict_edge_child[];
extern const uint8_t rg_dict_terminal[]; /* ノードごとのビット: そこで単語が終わるか */
extern const uint8_t rg_dict_min_len[];  /* ノードから最短で単語を打ち切るまでの残り文字数 */
