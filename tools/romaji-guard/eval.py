"""HMM の E/J 境界判定の精度を評価する。

記事単位で train / dev / test (70/10/20) に分け、dev で切り替えペナルティを選び、test で測る。
"""

import argparse
import pickle
import random
from pathlib import Path

from hmm import Model
from label import build

CACHE = Path("data/labeled.pkl")


def load_docs():
    if CACHE.exists():
        return pickle.loads(CACHE.read_bytes())
    docs = build(Path("data/articles.jsonl"))
    CACHE.write_bytes(pickle.dumps(docs))
    return docs


def boundaries(labs):
    return {(i, labs[i - 1] + labs[i]) for i in range(1, len(labs)) if labs[i] != labs[i - 1]}


def evaluate(model, chunks, lag):
    n = ok = 0
    ex_all = ex_mixed = n_mixed = 0
    tp = fp = fn = 0
    by_kind = {"EJ": [0, 0], "JE": [0, 0]}  # [正解数, 総数] (再現率)
    for ch in chunks:
        gold = [l for *_, l in ch]
        pred = model.decode([(c, up) for c, up, _ in ch], lag)
        n += len(gold)
        ok += sum(g == p for g, p in zip(gold, pred))
        same = gold == pred
        ex_all += same
        if len(set(gold)) > 1:
            n_mixed += 1
            ex_mixed += same
        gb, pb = boundaries(gold), boundaries(pred)
        tp += len(gb & pb)
        fp += len(pb - gb)
        fn += len(gb - pb)
        for b in gb:
            by_kind[b[1]][1] += 1
            by_kind[b[1]][0] += b in pb
    prec = tp / max(tp + fp, 1)
    rec = tp / max(tp + fn, 1)
    return {
        "char_acc": ok / n,
        "chunk_exact": ex_all / len(chunks),
        "mixed_exact": ex_mixed / max(n_mixed, 1),
        "bnd_P": prec,
        "bnd_R": rec,
        "bnd_F1": 2 * prec * rec / max(prec + rec, 1e-9),
        "EJ_recall": by_kind["EJ"][0] / max(by_kind["EJ"][1], 1),
        "JE_recall": by_kind["JE"][0] / max(by_kind["JE"][1], 1),
    }


def fmt(d):
    return "  ".join(f"{k}={v:.3f}" for k, v in d.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", default="3,4,5")
    ap.add_argument("--lags", default="0,1,2,3,4,full")
    args = ap.parse_args()

    docs = load_docs()
    random.Random(42).shuffle(docs)
    k1, k2 = int(len(docs) * 0.7), int(len(docs) * 0.8)
    flat = lambda ds: [c for d in ds for c in d["chunks"]]
    train, dev, test = flat(docs[:k1]), flat(docs[k1:k2]), flat(docs[k2:])

    nchar = sum(len(c) for c in test)
    ne = sum(l == "E" for c in test for *_, l in c)
    nmix = sum(len({l for *_, l in c}) > 1 for c in test)
    print(f"docs: train={k1} dev={k2 - k1} test={len(docs) - k2}")
    print(f"test: chunks={len(test)} mixed_chunks={nmix} chars={nchar} E_ratio={ne / nchar:.3f}"
          f"  (全部 J と答えたときの char_acc={1 - ne / nchar:.3f})")

    for use_case in (False, True):
        for n in map(int, args.orders.split(",")):
            best = None
            for sw in (-2.0, -4.0, -6.0, -8.0, -10.0):
                m = Model(n=n, switch_logp=sw, use_case=use_case).fit(train)
                r = evaluate(m, dev, None)
                if best is None or r["bnd_F1"] > best[1]["bnd_F1"]:
                    best = (sw, r)
            m = Model(n=n, switch_logp=best[0], use_case=use_case).fit(train)
            print(f"\n## n={n} case={'on' if use_case else 'off'} switch_logp={best[0]} (dev で選択)")
            for lag in args.lags.split(","):
                L = None if lag == "full" else int(lag)
                print(f"lag={lag:>4}  {fmt(evaluate(m, test, L))}")


if __name__ == "__main__":
    main()
