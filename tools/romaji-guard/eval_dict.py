"""辞書 (words.txt) のボーナスごとに、テストデータでの精度・待ち文字数と、自作例文での判定を見る。

    uv run python eval_dict.py [--quick] [--bonus 4,8,12,16] [--sw-sym]
"""

import random
import sys

from eval import load_docs
from eval_table import run
from hmm import Model
from table_model import Decoder, Trie, build_tables, load_words, sym

# 自作の例文 (コーパスの文章は使わない)
EXAMPLES = [
    "kubernetesnokurasuta", "kubectlwotsukau", "pytorchdegakusyuusuru", "tensorflowtokeras",
    "transformernoattention", "embeddingwomotomeru", "dockerfilewokaku", "terraformdekanrisuru",
    "fastapinoendpoint", "typescriptnokata", "githubactionsdebirudo", "prometheustografana",
    "nodenituite", "konodesune", "todokeru", "nanodesu", "kubetsusuru", "tokenaimondai",
    "modelwogakusyuu", "datasetwotsukuru", "inferencenojikan", "hogehoge",
]


def show(t, words_note):
    print(f"\n# 例文 ({words_note})")
    for s in EXAMPLES:
        dec = Decoder(t, 3, 48)
        labs = []
        for ch in s:
            labs += dec.push(sym(ch), False)
        labs += dec.flush()
        print(f"  {s:28s} {''.join('EJ'[x] for x in labs)}")


def main():
    docs = load_docs()
    random.Random(42).shuffle(docs)
    k1, k2 = int(len(docs) * 0.7), int(len(docs) * 0.8)
    flat = lambda ds: [c for d in ds for c in d["chunks"]]
    train, test = flat(docs[:k1]), flat(docs[k2:])
    if "--quick" in sys.argv:
        test = test[:8000]
    sw_sym = "--sw-sym" in sys.argv  # 切り替えを SW 記号で表すモデル (eval_effort.py の --sw-sym と同じ)
    m = Model(n=4, switch_logp=-1.0 if sw_sym else -4.0, use_case=True, sw_sym=sw_sym).fit(train)
    t = build_tables(m, 3)
    words = load_words("words.txt")
    print(f"辞書 {len(words)} 語")
    print("辞書なし:", run(Decoder(t, 3, 48), test), flush=True)
    show(t, "辞書なし")
    t.trie = Trie(words)
    for bonus in [int(a) for a in (sys.argv[sys.argv.index("--bonus") + 1].split(",")
                                   if "--bonus" in sys.argv else ["4", "8", "12", "16"])]:
        t.dict_bonus = bonus
        print(f"\nbonus={bonus}:", run(Decoder(t, 3, 48), test), flush=True)
        show(t, f"bonus={bonus}")


if __name__ == "__main__":
    main()
