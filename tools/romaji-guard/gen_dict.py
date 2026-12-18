"""英単語辞書 (words.txt) からファーム用のトライ木 (C ソース) を作り、C 実装のテスト用ゴールデンデータを作り直す。

    uv run python gen_dict.py           # words.txt を編集したらこれだけでよい (コーパスは不要)
    uv run python gen_dict.py --check   # 生成物が words.txt / rg_model_data.c と一致しているか (CI 用)

モデルの表は src/romaji_guard/rg_model_data.c から読み戻すので、学習コーパスが無くても動く。
学習コーパス (data/labeled.pkl) があれば、日本語の中によく出てくる語を警告する。

出力:
    ../../src/romaji_guard/rg_dict_data.c
    ../../tests/romaji_guard/golden.txt
"""

import pickle
import random
import sys
from pathlib import Path

from table_model import Decoder, Trie, load_tables_c, load_words, sym

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
WORDS = HERE / "words.txt"
MODEL_C = ROOT / "src/romaji_guard/rg_model_data.c"
DICT_C = ROOT / "src/romaji_guard/rg_dict_data.c"
GOLDEN = ROOT / "tests/romaji_guard/golden.txt"

DICT_BONUS = 12   # 辞書の単語を打ち切ったときの 1 文字あたりのボーナス (eval_dict.py で選んだ)
HOLD_DEPTH = 3    # 辞書の単語の 3 文字目から確定を待つ
LAG, MARGIN = 3, 48  # Kconfig のデフォルトと揃える

# ゴールデンデータ用の自作例文 (コーパスの文章はリポジトリに入れない)
EXAMPLES = [
    "Dockernoime-jiwotsukuru", "konoPRwodasu", "mainburanchinima-jisuru", "kubectldePodwokakuninsita",
    "Reactdekaita", "demosorehamuzukasii", "GitHubActionsdebirudosuru", "pushsitekudasai",
    "kyouhaiitenkidesune", "watashihaengineerdesu", "LANnisetsuzokusuru", "nanodemoii",
    "ZMKnomoju-ruwokaku", "HMMdehanteisuru", "toUTF", "Certificatemesse-zi",
    "kubernetesnokurasuta", "pytorchdegakusyuusuru", "tensorflowtokeras", "transformernoattention",
    "datasetwotsukuru", "modelwogakusyuu", "kubetsusuru", "todokeru", "tokenaimondai", "hogehoge",
]


def write_dict_c(trie: Trie) -> str:
    edges = sorted((parent << 5 | c, child)
                   for parent, ch in enumerate(trie.children) for c, child in ch.items())
    nodes = len(trie.children)
    assert nodes < 1 << 16, "辞書が大きすぎる (ノード数は uint16 に収める)"
    bits = [0] * ((nodes + 7) // 8)
    for i, term in enumerate(trie.terminal):
        if term:
            bits[i // 8] |= 1 << (i % 8)

    def arr(xs, per=12, fmt="{}"):
        xs = xs or [0]  # C では長さ 0 の配列を作れない
        rows = [", ".join(fmt.format(x) for x in xs[i:i + per]) for i in range(0, len(xs), per)]
        return "\n".join(f"    {r}," for r in rows)

    return f"""/* 自動生成: tools/romaji-guard/gen_dict.py (元は words.txt)。手で編集しない。 */

#include "rg_model.h"

const uint8_t rg_dict_bonus = {DICT_BONUS};
const uint8_t rg_dict_hold_depth = {HOLD_DEPTH};

const uint32_t rg_dict_edge_count = {len(edges)};
const uint32_t rg_dict_edge_keys[] = {{
{arr([k for k, _ in edges], 12, "0x{:05x}")}
}};
const uint16_t rg_dict_edge_child[] = {{
{arr([v for _, v in edges], 16)}
}};

const uint8_t rg_dict_terminal[] = {{
{arr(bits, 16, "0x{:02x}")}
}};
const uint8_t rg_dict_min_len[] = {{
{arr(trie.min_len, 24)}
}};
"""


def golden_inputs(rng: random.Random) -> list[str]:
    xs = list(EXAMPLES)
    letters = "abcdefghijklmnopqrstuvwxyz-"
    for _ in range(300):
        n = rng.randint(1, 40)
        xs.append("".join(c.upper() if c != "-" and rng.random() < 0.1 else c
                          for c in (rng.choice(letters) for _ in range(n))))
    for _ in range(300):  # 例文同士をつないだもの
        xs.append("".join(rng.sample(EXAMPLES, rng.randint(2, 4))))
    return xs


def write_golden(t) -> str:
    """1 行 1 ケース: 入力 (大文字 = Shift 付き) <TAB> 1 文字ごとに確定したラベル列を '/' 区切り、最後が区切り文字での確定。"""
    lines = []
    for s in golden_inputs(random.Random(0)):
        dec = Decoder(t, LAG, MARGIN)
        groups = []
        for ch in s:
            got = dec.push(sym(ch.lower()), ch.isupper())
            groups.append("".join("EJ"[x] for x in got))
        groups.append("".join("EJ"[x] for x in dec.flush()))
        lines.append(f"{s}\t{'/'.join(groups)}")
    return "\n".join(lines) + "\n"


def warn_japanese_like(words: list[str]) -> None:
    corpus = HERE / "data/labeled.pkl"
    if not corpus.exists():
        return
    import itertools
    docs = pickle.loads(corpus.read_bytes())
    ja = []
    for d in docs:
        for c in d["chunks"]:
            for lab, g in itertools.groupby(c, key=lambda x: x[2]):
                if lab == "J":
                    ja.append("".join(ch for ch, *_ in g))
    text = "|".join(ja)
    hits = sorted(((text.count(w), w) for w in words), reverse=True)
    hits = [(n, w) for n, w in hits if n >= 20]
    if hits:
        print("警告: 日本語 (ローマ字) の中によく出てくる語。誤判定のもとになるなら外す:")
        for n, w in hits:
            print(f"  {w}: {n} 回")


def main() -> None:
    words = load_words(WORDS)
    trie = Trie(words)
    t = load_tables_c(MODEL_C)
    t.trie, t.dict_bonus, t.hold_depth = trie, DICT_BONUS, HOLD_DEPTH
    outputs = {DICT_C: write_dict_c(trie), GOLDEN: write_golden(t)}

    if "--check" in sys.argv:
        stale = [p for p, s in outputs.items() if not p.exists() or p.read_text() != s]
        for p in stale:
            print(f"古い: {p.relative_to(ROOT)} (uv run python gen_dict.py で作り直す)")
        sys.exit(1 if stale else 0)

    for p, s in outputs.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(s)
    print(f"辞書: {len(words)} 語, ノード {len(trie.children)} -> {DICT_C.relative_to(ROOT)}")
    print(f"golden: {GOLDEN.relative_to(ROOT)}")
    warn_japanese_like(words)


if __name__ == "__main__":
    main()
