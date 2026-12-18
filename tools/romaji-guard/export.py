"""コーパス全体でモデルを学習し、ファーム用の表 (C ソース) と C 実装のテスト用ゴールデンデータを書き出す。

    uv run python fetch.py      # data/articles.jsonl (Qiita 公式 API。コーパス自体はリポジトリに入れない)
    uv run python export.py

出力:
    ../../src/romaji_guard/rg_model_data.c
    (続けて gen_dict.py を呼び、rg_dict_data.c と tests/romaji_guard/golden.txt も作り直す)
"""

from pathlib import Path

import gen_dict
from hmm import Model
from label import build
from table_model import N, SCALE, build_tables

ROOT = Path(__file__).resolve().parents[2]
MODEL_C = ROOT / "src/romaji_guard/rg_model_data.c"

MIN_COUNT = 3
SWITCH_LOGP = -4.0


def write_model_c(t) -> None:
    ng = sorted(t.ngram.items())
    bo = sorted(t.backoff.items())

    def arr(xs, per=12, fmt="0x{:06x}"):
        rows = [", ".join(fmt.format(x) for x in xs[i:i + per]) for i in range(0, len(xs), per)]
        return "\n".join(f"    {r}," for r in rows)

    MODEL_C.parent.mkdir(parents=True, exist_ok=True)
    MODEL_C.write_text(f"""/* 自動生成: tools/romaji-guard/export.py。手で編集しない。 */

#include "rg_model.h"

const uint8_t rg_uniform_cost[2] = {{{t.uniform[0]}, {t.uniform[1]}}};
const uint8_t rg_case_cost[2][2] = {{{{{t.case[0][0]}, {t.case[0][1]}}}, {{{t.case[1][0]}, {t.case[1][1]}}}}};
const uint8_t rg_start_cost[2] = {{{t.start[0]}, {t.start[1]}}};
const uint8_t rg_switch_cost = {t.switch};

const uint32_t rg_ngram_count = {len(ng)};
const uint32_t rg_ngram_keys[{len(ng)}] = {{
{arr([k for k, _ in ng])}
}};
const uint8_t rg_ngram_cost[{len(ng)}] = {{
{arr([v for _, v in ng], 24, "{}")}
}};

const uint32_t rg_backoff_count = {len(bo)};
const uint32_t rg_backoff_keys[{len(bo)}] = {{
{arr([k for k, _ in bo])}
}};
const uint8_t rg_backoff_cost[{len(bo)}] = {{
{arr([v for _, v in bo], 24, "{}")}
}};
""")
    size = (len(ng) + len(bo)) * 5
    print(f"model: n-gram={len(ng)} backoff={len(bo)} -> 約 {size / 1024:.0f} KB  ({MODEL_C})")


def main() -> None:
    docs = build(Path("data/articles.jsonl"))
    chunks = [c for d in docs for c in d["chunks"]]
    m = Model(n=N, switch_logp=SWITCH_LOGP, use_case=True).fit(chunks)
    t = build_tables(m, MIN_COUNT)
    print(f"SCALE={SCALE} (1 nat = {SCALE})")
    write_model_c(t)
    gen_dict.main()  # 辞書とゴールデンデータは新しい表で作り直す


if __name__ == "__main__":
    main()
