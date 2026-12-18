"""英語 (E) / ローマ字 (J) の2状態 HMM と固定遅延 Viterbi。

- 発生確率: 言語ごとの文字 n-gram (Witten-Bell 補間)。履歴は「その言語の区間が始まってから」の文字だけを使い、
  区間の先頭は BOS、区間の終わりでは EOS の確率も掛ける。
- 各状態は「その状態に至る最良パス」の履歴を持ち回す (MCU でも同じことをする想定の近似)。
- 大文字: P(upper | lang) を言語ごとに学習した値で掛ける (use_case=False なら無視)。
"""

import math
from collections import defaultdict

BOS, EOS = "^", "$"
SW = ">"  # sw_sym=True のとき: 切り替えで終わる区間の終わり / 切り替えで始まる区間の前の文脈
LANGS = ("E", "J")


class CharNgram:
    def __init__(self, n: int):
        self.n = n
        self.counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.vocab: set[str] = set()

    def fit(self, segments: list[str | tuple[str, str, str]]) -> "CharNgram":
        """segments は文字列か (前の文脈の記号, 区間, 終わりの記号)。文字列なら BOS ... EOS。"""
        for seg in segments:
            pre, seg, end = seg if isinstance(seg, tuple) else (BOS, seg, EOS)
            s = pre * (self.n - 1) + seg + end
            for i in range(self.n - 1, len(s)):
                self.vocab.add(s[i])
                for k in range(self.n):  # 長さ 0..n-1 の履歴すべてで数える
                    self.counts[s[i - k:i]][s[i]] += 1
        self._cache: dict[tuple[str, str], float] = {}
        self._tot = {h: sum(d.values()) for h, d in self.counts.items()}
        return self

    def prob(self, hist: str, c: str) -> float:
        key = (hist, c)
        if key in self._cache:
            return self._cache[key]
        p = 1.0 / (len(self.vocab) + 1)
        for k in range(0, self.n):
            h = hist[len(hist) - k:] if k else ""
            d = self.counts.get(h)
            if not d:
                continue
            tot, types = self._tot[h], len(d)
            lam = tot / (tot + types)
            p = lam * d.get(c, 0) / tot + (1 - lam) * p
        self._cache[key] = p
        return p

    def logp(self, hist: str, c: str) -> float:
        return math.log(self.prob(hist[-(self.n - 1):] if self.n > 1 else "", c))


class Model:
    def __init__(self, n: int = 4, switch_logp: float = -6.0, use_case: bool = True, sw_sym: bool = False):
        """sw_sym: 区間の終わりを「切り替え (SW)」と「チャンクの終わり (EOS)」で分け、切り替えの後の区間は
        SW を文脈にして始める。切り替えやすさが前後の文字で変わる (表を使うデコーダだけが対応)。"""
        self.n, self.switch_logp, self.use_case, self.sw_sym = n, switch_logp, use_case, sw_sym

    def fit(self, chunks: list[list[tuple[str, bool, str]]]) -> "Model":
        segs = {"E": [], "J": []}
        upper = {"E": [1, 2], "J": [1, 2]}  # [upper 数, 全体] (加算スムージング)
        for ch in chunks:
            cur, lab, pre = "", None, BOS
            for c, up, l in ch:
                upper[l][0] += up
                upper[l][1] += 1
                if l != lab and cur:
                    segs[lab].append((pre, cur, SW) if self.sw_sym else cur)
                    cur, pre = "", SW
                cur += c
                lab = l
            if cur:
                segs[lab].append((pre, cur, EOS) if self.sw_sym else cur)
        self.lm = {l: CharNgram(self.n).fit(segs[l]) for l in LANGS}
        self.case = {l: (math.log(upper[l][0] / upper[l][1]), math.log(1 - upper[l][0] / upper[l][1]))
                     for l in LANGS}
        # 開始状態の事前分布 (チャンクの最初の文字の言語)
        first = {l: 1 for l in LANGS}
        for ch in chunks:
            first[ch[0][2]] += 1
        tot = sum(first.values())
        self.start = {l: math.log(first[l] / tot) for l in LANGS}
        return self

    def _emit(self, lang: str, hist: str, c: str, up: bool) -> float:
        s = self.lm[lang].logp(BOS * (self.n - 1) + hist, c)
        if self.use_case:
            s += self.case[lang][0] if up else self.case[lang][1]
        return s

    def decode(self, chunk: list[tuple[str, bool]], lag: int | None) -> list[str]:
        """lag=None なら全体を見てから決める (オフラインの上限)。
        lag=L なら時刻 t で t-L 文字目のラベルを確定し、以後は変えない (オンライン)。
        確定済みのラベルと矛盾するパスは捨てる。チャンクの終わり (区切り) では残りを一括で確定する。"""
        NEG = -1e18
        # 各状態: (score, 現在の区間の文字列, ラベル列)
        beams: dict[str, tuple[float, str, list[str]]] = {}
        fixed: list[str] = []
        for t, (c, up) in enumerate(chunk):
            new = {}
            for l in LANGS:
                best = (NEG, "", [])
                if t == 0:
                    best = (self.start[l] + self._emit(l, "", c, up), c, [l])
                else:
                    for pl, (ps, seg, labs) in beams.items():
                        if ps <= NEG:
                            continue
                        if pl == l:
                            s = ps + self._emit(l, seg, c, up)
                            cand = (s, seg + c, labs + [l])
                        else:
                            s = (ps + self.lm[pl].logp(BOS * (self.n - 1) + seg, EOS)
                                 + self.switch_logp + self._emit(l, "", c, up))
                            cand = (s, c, labs + [l])
                        # 確定済みのラベルと矛盾するパスは捨てる
                        if cand[0] > best[0] and cand[2][:len(fixed)] == fixed:
                            best = cand
                new[l] = best
            beams = new
            if lag is not None and t - lag >= 0 and len(fixed) == t - lag:
                top = max(beams.values(), key=lambda b: b[0])
                fixed.append(top[2][t - lag])
        final = {l: (s + self.lm[l].logp(BOS * (self.n - 1) + seg, EOS), labs)
                 for l, (s, seg, labs) in beams.items() if s > NEG}
        return max(final.values(), key=lambda x: x[0])[1]
