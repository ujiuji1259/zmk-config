"""ファームに載せる形のモデル (量子化したバックオフ n-gram 表) と、C 実装と同じ挙動のデコーダ。

C 側 (src/romaji_guard/rg_hmm.c) はこのファイルのデコーダを整数演算のまま移植したもので、
tests/ で同じ入力に対する出力が一致することを確認する。

- 記号: 0=BOS, 1..26=a..z, 27='-', 28=EOS。5bit ずつ詰めてキーにする。
- コストは「-log 確率 × SCALE」を整数に丸めたもの (小さいほど良い)。
- 言語モデルは Witten-Bell 補間をバックオフ形式に展開したもの:
  観測済みの (文脈, 文字) は補間後の確率をそのまま持ち、未観測なら文脈のバックオフ重みを足して文脈を1文字短くする。
"""

import math
from dataclasses import dataclass, field

from hmm import BOS, EOS, LANGS, Model

SCALE = 8          # 1 nat = 8
MAX_COST = 255     # 表の値は uint8
N = 4              # 4-gram (文脈 3 文字)
LANG_IDX = {"E": 0, "J": 1}


def sym(c: str) -> int:
    if c == BOS:
        return 0
    if c == EOS:
        return 28
    if c == "-":
        return 27
    return ord(c) - ord("a") + 1


def key(lang: int, ctx: tuple[int, ...], c: int) -> int:
    """(言語, 文脈の長さ, 文脈, 文字) を 1 つの uint32 にする。"""
    k = lang << 23 | len(ctx) << 20
    for i, s in enumerate(ctx):
        k |= s << (5 * (i + 1))
    return k | c


def ctx_key(lang: int, ctx: tuple[int, ...]) -> int:
    return key(lang, ctx, 31)  # 文字の位置に 31 (未使用) を入れて文脈そのもののキーにする


def q(logp: float) -> int:
    return max(0, min(MAX_COST, round(-logp * SCALE)))


@dataclass
class Tables:
    ngram: dict[int, int] = field(default_factory=dict)    # key -> cost
    backoff: dict[int, int] = field(default_factory=dict)  # ctx_key -> cost
    uniform: list[int] = field(default_factory=list)       # 言語ごとの未知文字コスト
    case: list[list[int]] = field(default_factory=list)    # [lang][upper]
    start: list[int] = field(default_factory=list)         # [lang]
    switch: int = 0


def build_tables(m: Model, min_count: int = 2) -> Tables:
    """学習済みの Model から表を作る。2 文字以上の n-gram は出現回数 min_count 未満を捨てる。"""
    t = Tables()
    for lang in LANGS:
        li = LANG_IDX[lang]
        lm = m.lm[lang]
        for h, d in lm.counts.items():
            if len(h) > N - 1:
                continue
            ctx = tuple(sym(c) for c in h)
            tot, types = lm._tot[h], len(d)
            t.backoff[ctx_key(li, ctx)] = q(math.log(types / (tot + types)))
            for c, cnt in d.items():
                if len(h) >= 1 and cnt < min_count:
                    continue
                t.ngram[key(li, ctx, sym(c))] = q(math.log(lm.prob(h, c)))
        t.uniform.append(q(math.log(1.0 / (len(lm.vocab) + 1))))
        t.case.append([q(m.case[lang][1]), q(m.case[lang][0])])
        t.start.append(q(m.start[lang]))
    t.switch = q(m.switch_logp)
    return t


def lm_cost(t: Tables, lang: int, ctx: tuple[int, int, int], c: int) -> int:
    acc = 0
    for k in range(N - 1, -1, -1):
        h = ctx[N - 1 - k:]
        v = t.ngram.get(key(lang, h, c))
        if v is not None:
            return acc + v
        acc += t.backoff.get(ctx_key(lang, h), 0)
    return acc + t.uniform[lang]


INF = 1 << 30
WINDOW = 32  # ラベル履歴のビット数 (C では uint32)


@dataclass
class Beam:
    cost: int = INF
    ctx: tuple[int, int, int] = (0, 0, 0)
    labels: int = 0  # bit i = 時刻 (t - i) のラベル (1=J)


class Decoder:
    """1 文字ずつ受け取り、確定したラベルを返す固定遅延 Viterbi。

    lag: 確定までに待つ最大文字数。
    margin: 最良パスからのコスト差が margin 以内のビームが全部同じラベルなら、lag を待たずに確定する
            (None なら早期確定しない)。
    """

    def __init__(self, t: Tables, lag: int = 3, margin: int | None = None):
        self.t, self.lag, self.margin = t, lag, margin
        self.reset()

    def reset(self):
        self.beams = [Beam(), Beam()]
        self.n = 0          # 受け取った文字数
        self.nfixed = 0     # 確定した文字数
        self.fixed = 0      # 確定済みラベル (bit i = 時刻 nfixed-1-i)。WINDOW 内だけ使う

    def _emit(self, lang, ctx, c, up):
        return lm_cost(self.t, lang, ctx, c) + self.t.case[lang][1 if up else 0]

    def _consistent(self, labels_after: int) -> bool:
        """新しいパス (bit0 = 今の文字) が確定済みラベルと矛盾しないか。"""
        # 確定済みのうち WINDOW 内に残っている位置を比べる
        for pos in range(max(0, self.n + 1 - WINDOW), self.nfixed):
            bit_path = (labels_after >> (self.n - pos)) & 1
            bit_fixed = (self.fixed >> (self.nfixed - 1 - pos)) & 1
            if bit_path != bit_fixed:
                return False
        return True

    def push(self, c: int, up: bool) -> list[int]:
        t = self.t
        new = [Beam(), Beam()]
        for li in (0, 1):
            best = Beam()
            if self.n == 0:
                best = Beam(t.start[li] + self._emit(li, (0, 0, 0), c, up), (0, 0, c), li)
            else:
                for pi in (li, 1 - li):  # 同じ状態からの遷移を先に見る (同点なら同じ状態を優先)
                    pb = self.beams[pi]
                    if pb.cost >= INF:
                        continue
                    if pi == li:
                        cost = pb.cost + self._emit(li, pb.ctx, c, up)
                        ctx = (pb.ctx[1], pb.ctx[2], c)
                    else:
                        cost = (pb.cost + lm_cost(t, pi, pb.ctx, 28) + t.switch
                                + self._emit(li, (0, 0, 0), c, up))
                        ctx = (0, 0, c)
                    labels = ((pb.labels << 1) | li) & 0xFFFFFFFF
                    if cost < best.cost and self._consistent(labels):
                        best = Beam(cost, ctx, labels)
            new[li] = best
        # コストが積み上がって溢れないよう、最良のビームを 0 に揃える (比較は差だけなので結果は変わらない)
        low = min(b.cost for b in new)
        for b in new:
            if b.cost < INF:
                b.cost -= low
        self.beams = new
        self.n += 1
        return self._decide()

    def _label_at(self, beam: Beam, pos: int) -> int:
        return (beam.labels >> (self.n - 1 - pos)) & 1

    def _fix(self, lab: int) -> int:
        self.fixed = ((self.fixed << 1) | lab) & 0xFFFFFFFF
        self.nfixed += 1
        return lab

    def _decide(self) -> list[int]:
        out = []
        best = min(self.beams, key=lambda b: b.cost)
        while self.nfixed < self.n:
            pos = self.nfixed
            if self.n - pos > self.lag:
                out.append(self._fix(self._label_at(best, pos)))
                continue
            if self.margin is not None:
                near = [b for b in self.beams if b.cost - best.cost <= self.margin]
                labs = {self._label_at(b, pos) for b in near}
                if len(labs) == 1:
                    out.append(self._fix(labs.pop()))
                    continue
            break
        return out

    def flush(self) -> list[int]:
        """区切り文字で残りを全部確定する (区間の終わりの EOS コストも含めて最良を選ぶ)。"""
        if self.n == 0:
            return []
        fin = [b.cost + lm_cost(self.t, li, b.ctx, 28) if b.cost < INF else INF
               for li, b in enumerate(self.beams)]
        best = self.beams[0] if fin[0] <= fin[1] else self.beams[1]
        out = [self._fix(self._label_at(best, pos)) for pos in range(self.nfixed, self.n)]
        self.reset()
        return out
