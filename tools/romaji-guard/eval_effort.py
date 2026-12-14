"""人がどれだけ直さないといけないかを、テストデータで見積もる。

境界の F1 ではなく、人の手間 (直す回数と、そのための打鍵数) で比べる。比べるのは次の 3 つ。

- 手動: 自動切り替えなし。人が毎回正しくかな / 英数キーを押す (押し忘れない理想の人)。
  手間 = 必要な切り替えの回数 (1 回 1 打鍵)。モードはチャンク (区切り) をまたいで引き継ぐ
- かなのまま: 切り替えない。英語の区間はすべて直す
- 自動: romaji-guard (実機と同じ表と辞書)

直す回数は、判定が外れた文字の連続 (区間) の数。1 区間を 1 回の修正とする。
直す打鍵数は、外れた区間を BS で消し、モードを変えて打ち直し、モードを戻す、として 2L + 2 (L は区間の文字数) で見積もる。
英語が未確定のかなになった誤り (E→J) は F10 などでもっと安く直せることもあるので、向きごとにも数える。

    uv run python eval_effort.py [--quick] [--no-dict]
"""

import random
import sys
from collections import Counter
from pathlib import Path

from eval import load_docs
from gen_dict import DICT_BONUS, HOLD_DEPTH, MODEL_C, WORDS
from table_model import Decoder, Trie, load_tables_c, load_words, sym

E, J = 0, 1


def spans(gold, pred):
    """外れた区間を (向き, 長さ) で返す。向きは 'E→J' (英語がかなになった) か 'J→E'。"""
    out, i = [], 0
    while i < len(gold):
        if gold[i] == pred[i]:
            i += 1
            continue
        k = i
        while k < len(gold) and gold[k] != pred[k] and gold[k] == gold[i]:
            k += 1
        out.append(("E→J" if gold[i] == E else "J→E", k - i))
        i = k
    return out


def switches(labels, mode):
    """labels を打つのに必要な切り替えの回数と、打ち終えたときのモード。"""
    n = 0
    for lab in labels:
        if lab != mode:
            n += 1
            mode = lab
    return n, mode


def main():
    docs = load_docs()
    random.Random(42).shuffle(docs)
    test = docs[int(len(docs) * 0.8):]
    if "--quick" in sys.argv:
        test = test[:60]

    t = load_tables_c(MODEL_C)
    if "--no-dict" not in sys.argv:
        t.trie, t.dict_bonus, t.hold_depth = Trie(load_words(WORDS)), DICT_BONUS, HOLD_DEPTH
    dec = Decoder(t, 3, 48)

    chars = chunks = 0
    manual = 0
    kana_fix = Counter()
    auto_fix, auto_keys, auto_len = Counter(), Counter(), Counter()
    kana_keys = 0
    chunks_bad = 0
    for d in test:
        mode = None  # 手動の人のモード (最初の 1 回の切り替えは数えない)
        for ch in d["chunks"]:
            gold = [E if l == "E" else J for *_, l in ch]
            chars += len(gold)
            chunks += 1

            n, new_mode = switches(gold, gold[0] if mode is None else mode)
            manual += n
            mode = new_mode

            for kind, L in spans(gold, [J] * len(gold)):
                kana_fix[kind] += 1
                kana_keys += 2 * L + 2

            dec.reset()
            pred = []
            for c, up, _ in ch:
                pred += dec.push(sym(c), up)
            pred += dec.flush()
            bad = spans(gold, pred)
            chunks_bad += bool(bad)
            for kind, L in bad:
                auto_fix[kind] += 1
                auto_keys[kind] += 2 * L + 2
                auto_len[kind] += L

    per = lambda x: f"{x / chars * 1000:6.2f}"
    print(f"テスト: {len(test)} 記事, {chunks} チャンク, {chars} 文字 (数字は 1000 文字あたり)\n")
    print(f"{'':16s}{'直す/押す回数':>14s}{'余分な打鍵':>12s}")
    print(f"{'手動 (理想)':16s}{per(manual):>14s}{per(manual):>12s}   かな/英数キーを押す回数")
    print(f"{'かなのまま':16s}{per(sum(kana_fix.values())):>14s}{per(kana_keys):>12s}")
    tot_fix, tot_keys = sum(auto_fix.values()), sum(auto_keys.values())
    print(f"{'自動':16s}{per(tot_fix):>14s}{per(tot_keys):>12s}")
    for kind in ("E→J", "J→E"):
        avg = auto_len[kind] / max(auto_fix[kind], 1)
        print(f"{'  うち ' + kind:16s}{per(auto_fix[kind]):>14s}{per(auto_keys[kind]):>12s}   平均 {avg:.1f} 文字")
    print(f"\n直す箇所のあるチャンク: {chunks_bad / chunks:.1%}")
    print(f"自動の修正 1 回は、手動の切り替え {manual / max(tot_fix, 1):.1f} 回分")


if __name__ == "__main__":
    main()
