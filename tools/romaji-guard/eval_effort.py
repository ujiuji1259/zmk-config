"""人がどれだけ直さないといけないかを、テストデータで見積もる。

境界の F1 ではなく、人の手間 (直す回数と、そのための打鍵数) で比べる。比べるのは次の 3 つ。

- 手動: 自動切り替えなし。人が毎回正しくかな / 英数キーを押す (押し忘れない理想の人)。
  手間 = 必要な切り替えの回数 (1 回 1 打鍵)。モードはチャンク (区切り) をまたいで引き継ぐ
- かなのまま: 切り替えない。英語の区間はすべて直す
- 自動: romaji-guard (実機と同じ表と辞書)

直す回数は、判定が外れた文字の連続 (区間) の数。1 区間を 1 回の修正とする。
直す打鍵数は、外れた区間を BS で消し、モードを変えて打ち直し、モードを戻す、として 2L + 2 (L は区間の文字数) で見積もる。
英語が未確定のかなになった誤り (E→J) は F10 などでもっと安く直せることもあるので、向きごとにも数える。

    uv run python eval_effort.py [--quick] [--no-dict] [--lower] [--no-case] [--sw-sym]

--lower は大文字を使わずに全部小文字で打った場合 (Shift の手がかりなし)。
--no-case は大文字の手がかりを使わないモデルで判定する。
--sw-sym は切り替えを SW 記号で表すモデル (切り替えやすさが前後の文字で変わる。Model.sw_sym) で判定する。
"""

import random
import sys
from collections import Counter
from pathlib import Path

from eval import load_docs
from export import MIN_COUNT, SWITCH_LOGP
from gen_dict import DICT_BONUS, HOLD_DEPTH, WORDS
from hmm import Model
from table_model import N, Decoder, Trie, build_tables, load_words, sym

E, J = 0, 1
SW_SYM_LOGP = -1.0  # --sw-sym のときの切り替えの定数 (dev で 0〜-4 を比べて選んだ)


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


def runs(labels):
    """同じラベルの連続 (語のまとまり) を [start, end) で返す。"""
    out, i = [], 0
    while i < len(labels):
        k = i
        while k < len(labels) and labels[k] == labels[i]:
            k += 1
        out.append((i, k))
        i = k
    return out


def run_fixes(gold, pred):
    """人が直すまとまりを返す。正解の区間 (語) のうち 1 文字でも外れたものを「直す語」とし、
    隣り合う直す語は境界をはさんで一度に直すので 1 回にまとめる。各まとまりの文字数を返す。"""
    groups, cur = [], 0
    for a, b in runs(gold):
        if gold[a:b] != pred[a:b]:
            cur += b - a
        elif cur:
            groups.append(cur)
            cur = 0
    if cur:
        groups.append(cur)
    return groups


def boundary_stats(gold, pred):
    """正解の境界を位置まで合わせて再現できた数・外した数と、正解にない余計な境界の数。"""
    g = {i for i in range(1, len(gold)) if gold[i] != gold[i - 1]}
    p = {i for i in range(1, len(pred)) if pred[i] != pred[i - 1]}
    return len(g & p), len(g - p), len(p - g)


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
    train, test = docs[:int(len(docs) * 0.7)], docs[int(len(docs) * 0.8):]
    if "--quick" in sys.argv:
        test = test[:60]

    # 実機の表 (rg_model_data.c) は全記事で学習しているので使わない。同じ設定で学習用の記事だけから作る
    use_case = "--no-case" not in sys.argv
    sw_sym = "--sw-sym" in sys.argv
    m = Model(n=N, switch_logp=SW_SYM_LOGP if sw_sym else SWITCH_LOGP, use_case=use_case, sw_sym=sw_sym).fit([c for d in train for c in d["chunks"]])
    t = build_tables(m, MIN_COUNT)
    if not use_case:
        t.case = [[0, 0], [0, 0]]  # build_tables は use_case を見ないので、大文字のコストをここで消す
    if "--no-dict" not in sys.argv:
        t.trie, t.dict_bonus, t.hold_depth = Trie(load_words(WORDS)), DICT_BONUS, HOLD_DEPTH
    dec = Decoder(t, 3, 48)

    chars = chunks = 0
    manual = 0
    kana_fix = Counter()
    auto_fix, auto_keys, auto_len = Counter(), Counter(), Counter()
    kana_keys = 0
    chunks_bad = 0
    word_fix = word_keys = 0
    gold_runs = bad_runs = 0
    b_ok = b_miss = b_extra = 0
    sw_gold = sw_pred = sw_hit = 0
    for d in test:
        mode = None  # 手動の人のモード (最初の 1 回の切り替えは数えない)
        g_prev = p_prev = None  # 切り替えの位置を比べるための直前の文字のラベル (チャンクをまたぐ)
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
                pred += dec.push(sym(c), up and "--lower" not in sys.argv)
            pred += dec.flush()
            bad = spans(gold, pred)
            groups = run_fixes(gold, pred)
            word_fix += len(groups)
            word_keys += sum(2 * L + 2 for L in groups)
            rs = runs(gold)
            gold_runs += len(rs)
            bad_runs += sum(gold[a:b] != pred[a:b] for a, b in rs)
            ok, miss, extra = boundary_stats(gold, pred)
            for g, q in zip(gold, pred):
                gs, ps = g_prev is not None and g != g_prev, p_prev is not None and q != p_prev
                sw_gold, sw_pred, sw_hit = sw_gold + gs, sw_pred + ps, sw_hit + (gs and ps and g == q)
                g_prev, p_prev = g, q
            b_ok, b_miss, b_extra = b_ok + ok, b_miss + miss, b_extra + extra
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
    print(f"{'自動 (語ごと)':16s}{per(word_fix):>14s}{per(word_keys):>12s}   外れた語と隣の外れた語をまとめて打ち直す")
    nb = b_ok + b_miss
    print(f"\n語 (同じラベルの連続): {per(gold_runs)} / 1000 文字, うち外れたもの {bad_runs / gold_runs:.1%}")
    print(f"境界: 正解 {per(nb)} / 1000 文字, 位置まで一致 {b_ok / nb:.1%}, 外した {per(b_miss)}, 余計な境界 {per(b_extra)}")
    print(f"\n必要な切り替え (正解) {per(sw_gold)} / 1000 文字。100 回あたりの修正 {word_fix / sw_gold * 100:.1f} 回 (語ごと)")
    print(f"自動の切り替え {per(sw_pred)} / 1000 文字。正しい位置・向き {sw_hit / sw_pred:.1%}, "
          f"必要な切り替えのうち自動で当たった {sw_hit / sw_gold:.1%}")
    print(f"\n直す箇所のあるチャンク: {chunks_bad / chunks:.1%}")
    print(f"自動の修正 1 回は、手動の切り替え {manual / max(tot_fix, 1):.1f} 回分")


if __name__ == "__main__":
    main()
