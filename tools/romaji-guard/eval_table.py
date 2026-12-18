"""量子化・枝刈りした表と早期確定の設定ごとに、精度と「何文字待ったか」を測る。"""

import random
import sys
from collections import Counter

from eval import boundaries, load_docs
from hmm import Model
from table_model import Decoder, build_tables, sym


def run(dec: Decoder, chunks):
    n = ok = tp = fp = fn = mixed = mixed_ok = 0
    delays = Counter()
    for ch in chunks:
        gold = [0 if l == "E" else 1 for *_, l in ch]
        pred = []
        for i, (c, up, _) in enumerate(ch):
            got = dec.push(sym(c), up)
            for _ in got:
                delays[i - len(pred)] += 1
                pred.append(_)
        rest = dec.flush()
        for _ in rest:
            delays["区切りで確定"] += 1
            pred.append(_)
        n += len(gold)
        ok += sum(a == b for a, b in zip(gold, pred))
        g, p = boundaries("".join("EJ"[x] for x in gold)), boundaries("".join("EJ"[x] for x in pred))
        tp += len(g & p); fp += len(p - g); fn += len(g - p)
        if len(set(gold)) > 1:
            mixed += 1
            mixed_ok += gold == pred
    P, R = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    tot = sum(delays.values())
    num = {k: v for k, v in delays.items() if isinstance(k, int)}
    avg = sum(k * v for k, v in num.items()) / max(sum(num.values()), 1)
    dist = "  ".join(f"{k}:{v / tot:.1%}" for k, v in sorted(num.items())) + f"  区切り:{delays['区切りで確定'] / tot:.1%}"
    return (f"char_acc={ok / n:.4f} bnd_F1={2 * P * R / max(P + R, 1e-9):.3f} mixed_exact={mixed_ok / mixed:.3f}"
            f" | 平均待ち={avg:.2f}文字 | 待ち文字数の分布 {dist}")


def main():
    docs = load_docs()
    random.Random(42).shuffle(docs)
    k1, k2 = int(len(docs) * 0.7), int(len(docs) * 0.8)
    flat = lambda ds: [c for d in ds for c in d["chunks"]]
    train, test = flat(docs[:k1]), flat(docs[k2:])
    if "--quick" in sys.argv:
        test = test[:8000]
    m = Model(n=4, switch_logp=-4.0, use_case=True).fit(train)
    for min_count in (1, 2, 3):
        t = build_tables(m, min_count)
        print(f"\n## min_count={min_count}  n-gram={len(t.ngram)} backoff={len(t.backoff)}"
              f"  推定サイズ={(len(t.ngram) + len(t.backoff)) * 5 / 1024:.0f}KB", flush=True)
        for margin in (None, 80, 48, 24):
            print(f"lag=3 margin={margin}:", run(Decoder(t, 3, margin), test), flush=True)


if __name__ == "__main__":
    main()
