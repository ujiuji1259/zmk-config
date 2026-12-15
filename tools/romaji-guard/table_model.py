"""ファームに載せる形のモデル (量子化したバックオフ n-gram 表) と、C 実装と同じ挙動のデコーダ。

C 側 (src/romaji_guard/rg_hmm.c) はこのファイルのデコーダを整数演算のまま移植したもので、
tests/ で同じ入力に対する出力が一致することを確認する。

- 記号: 0=BOS, 1..26=a..z, 27='-', 28=EOS, 29=SW (sw_sym のときの切り替え)。5bit ずつ詰めてキーにする。
- コストは「-log 確率 × SCALE」を整数に丸めたもの (小さいほど良い)。
- 言語モデルは Witten-Bell 補間をバックオフ形式に展開したもの:
  観測済みの (文脈, 文字) は補間後の確率をそのまま持ち、未観測なら文脈のバックオフ重みを足して文脈を1文字短くする。
"""

import math
from dataclasses import dataclass, field

from hmm import BOS, EOS, LANGS, SW, Model

SCALE = 8          # 1 nat = 8
MAX_COST = 255     # 表の値は uint8
N = 4              # 4-gram (文脈 3 文字)
LANG_IDX = {"E": 0, "J": 1}


def sym(c: str) -> int:
    if c == BOS:
        return 0
    if c == EOS:
        return 28
    if c == SW:
        return 29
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


class Trie:
    """辞書の英単語のトライ木。ノード 0 が根。C 側には (親ノード, 文字) -> 子ノード の表として載せる。"""

    def __init__(self, words: list[str]):
        self.children: list[dict[int, int]] = [{}]
        self.terminal: list[bool] = [False]
        for w in words:
            node = 0
            for ch in w:
                c = sym(ch)
                nxt = self.children[node].get(c)
                if nxt is None:
                    nxt = len(self.children)
                    self.children[node][c] = nxt
                    self.children.append({})
                    self.terminal.append(False)
                node = nxt
            self.terminal[node] = True
        # ノードから最短で単語を打ち切るまでに、あと何文字要るか (途中の単語のボーナスの見積もりに使う)
        self.min_len = [0] * len(self.children)
        for node in reversed(range(len(self.children))):  # 子は親より後に作られる
            if not self.terminal[node] and self.children[node]:
                self.min_len[node] = min(self.min_len[ch] + 1 for ch in self.children[node].values())

    def child(self, node: int, c: int) -> int:
        return self.children[node].get(c, -1)


@dataclass
class Tables:
    ngram: dict[int, int] = field(default_factory=dict)    # key -> cost
    backoff: dict[int, int] = field(default_factory=dict)  # ctx_key -> cost
    uniform: list[int] = field(default_factory=list)       # 言語ごとの未知文字コスト
    case: list[list[int]] = field(default_factory=list)    # [lang][upper]
    start: list[int] = field(default_factory=list)         # [lang]
    switch: int = 0
    sw_sym: bool = False                                   # 切り替えを SW 記号で表すか (Model.sw_sym)
    prune_fixed: bool = False                              # ラベルを確定したら、それと矛盾するビームを捨てる
    trie: Trie = field(default_factory=lambda: Trie([]))   # 辞書 (空なら辞書なし)
    dict_bonus: int = 0                                    # 辞書の単語を打ち切ったときの 1 文字あたりのボーナス
    hold_depth: int = 3                                    # 辞書の単語の何文字目から確定を待つか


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
    t.sw_sym = m.sw_sym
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
MAX_HOLD = 24  # 辞書の単語の途中でも、これ以上は待たない (WINDOW に収めるため)
E, J, D = 0, 1, 2  # D = 辞書の単語をなぞっている状態 (ラベルは E)


@dataclass
class Beam:
    cost: int = INF
    ctx: tuple[int, int, int] = (0, 0, 0)
    labels: int = 0  # bit i = 時刻 (t - i) のラベル (1=J)
    node: int = 0    # D のみ: トライ木のノード
    depth: int = 0   # D のみ: 今の単語の何文字目か


class Decoder:
    """1 文字ずつ受け取り、確定したラベルを返す固定遅延 Viterbi。

    状態は E (英語)・J (ローマ字)・D (辞書の英単語) の 3 つ。D は E の言語モデルで文字を出しつつ
    トライ木をなぞり、単語を最後まで打ったら 1 文字あたり dict_bonus のボーナスが付く (途中なら付かない)。
    D がまだ単語の途中で、打ち切ればボーナスで最良になり得る間は、その単語の文字は lag を超えても確定を待つ。

    lag: 確定までに待つ最大文字数 (辞書の単語の途中を除く)。
    margin: 最良パスからのコスト差が margin 以内のビームが全部同じラベルなら、lag を待たずに確定する
            (None なら早期確定しない)。
    """

    def __init__(self, t: Tables, lag: int = 3, margin: int | None = None):
        self.t, self.lag, self.margin = t, lag, margin
        self.reset()

    def reset(self):
        self.beams = [Beam(), Beam(), Beam()]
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

    def _switch(self, lang: int, ctx, c: int, up: bool) -> int:
        """lang の区間を ctx の後で終えて切り替え、相手の言語の区間を c で始めるコスト。"""
        t = self.t
        out, pad = (29, 29) if t.sw_sym else (28, 0)
        return lm_cost(t, lang, ctx, out) + t.switch + self._emit(1 - lang, (pad, pad, pad), c, up)

    def _word_bonus(self, node: int, depth: int) -> int:
        return self.t.dict_bonus * depth if self.t.trie.terminal[node] else 0

    def _ends_word(self, b: Beam) -> bool:
        return b.cost < INF and self.t.trie.terminal[b.node]

    def _cands(self, li: int, c: int, up: bool):
        """状態 li に今の文字 c で入る候補 (cost, ctx, node, depth, 前の状態) を、同点時に優先する順に返す。"""
        t, bE, bJ, bD = self.t, *self.beams
        shift = lambda b: (b.ctx[1], b.ctx[2], c)
        bos = (29, 29, c) if t.sw_sym else (0, 0, c)  # 切り替えの後の区間の文脈
        out = []
        if li == E:
            if bE.cost < INF:
                out.append((bE.cost + self._emit(E, bE.ctx, c, up), shift(bE), 0, 0, bE))
            if bJ.cost < INF:
                out.append((bJ.cost + self._switch(J, bJ.ctx, c, up),
                            bos, 0, 0, bJ))
            if self._ends_word(bD):  # 辞書の単語に続けて英語
                out.append((bD.cost + self._emit(E, bD.ctx, c, up), shift(bD), 0, 0, bD))
        elif li == J:
            if bJ.cost < INF:
                out.append((bJ.cost + self._emit(J, bJ.ctx, c, up), shift(bJ), 0, 0, bJ))
            if bE.cost < INF:
                out.append((bE.cost + self._switch(E, bE.ctx, c, up),
                            bos, 0, 0, bE))
            if self._ends_word(bD):
                out.append((bD.cost + self._switch(E, bD.ctx, c, up),
                            bos, 0, 0, bD))
        else:
            trie = t.trie
            if bD.cost < INF:  # 単語の続き (打ち切っていたなら付けていたボーナスを戻す)
                ch = trie.child(bD.node, c)
                if ch >= 0:
                    raw = bD.cost + self._word_bonus(bD.node, bD.depth)
                    out.append((raw + self._emit(E, bD.ctx, c, up) - self._word_bonus(ch, bD.depth + 1),
                                shift(bD), ch, bD.depth + 1, bD))
            ch = trie.child(0, c)  # 新しい単語を始める
            if ch >= 0:
                first = self._word_bonus(ch, 1)
                if self._ends_word(bD):
                    out.append((bD.cost + self._emit(E, bD.ctx, c, up) - first, shift(bD), ch, 1, bD))
                if bE.cost < INF:
                    out.append((bE.cost + self._emit(E, bE.ctx, c, up) - first, shift(bE), ch, 1, bE))
                if bJ.cost < INF:
                    out.append((bJ.cost + self._switch(J, bJ.ctx, c, up) - first, bos, ch, 1, bJ))
        return out

    def push(self, c: int, up: bool) -> list[int]:
        t = self.t
        new = [Beam(), Beam(), Beam()]
        for li in (E, J, D):
            lab = 1 if li == J else 0
            best = Beam()
            if self.n == 0:
                if li == D:
                    ch = t.trie.child(0, c)
                    if ch >= 0:
                        best = Beam(t.start[E] + self._emit(E, (0, 0, 0), c, up) - self._word_bonus(ch, 1),
                                    (0, 0, c), lab, ch, 1)
                else:
                    best = Beam(t.start[li] + self._emit(li, (0, 0, 0), c, up), (0, 0, c), lab)
            else:
                for cost, ctx, node, depth, pb in self._cands(li, c, up):
                    labels = ((pb.labels << 1) | lab) & 0xFFFFFFFF
                    if cost < best.cost and self._consistent(labels):
                        best = Beam(cost, ctx, labels, node, depth)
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
        if self.t.prune_fixed:  # 確定と矛盾するビームが残ると、flush で確定済みの前半と継ぎはぎになる
            for b in self.beams:
                if b.cost < INF and self._label_at(b, self.nfixed) != lab:
                    b.cost = INF
        self.fixed = ((self.fixed << 1) | lab) & 0xFFFFFFFF
        self.nfixed += 1
        return lab

    def _hope(self, i: int, b: Beam) -> int:
        """判断に使うコスト。D が単語の途中なら、最短で打ち切れたときのボーナスを先取りする。"""
        if i == D and b.cost < INF and not self.t.trie.terminal[b.node]:
            if b.depth < self.t.hold_depth:
                return INF  # 単語の頭 1, 2 文字だけでは待たない (日本語を打っているときの遅れを抑える)
            return b.cost - self.t.dict_bonus * (b.depth + self.t.trie.min_len[b.node])
        return b.cost

    def _decide(self) -> list[int]:
        out = []
        best = min(self.beams, key=lambda b: b.cost)  # 同点なら E, J, D の順
        hope = [self._hope(i, b) for i, b in enumerate(self.beams)]
        bD = self.beams[D]
        # 辞書の単語の途中で、打ち切れば最良になり得るなら、その単語の文字は確定を待つ
        word_start = self.n - bD.depth if hope[D] <= best.cost and hope[D] != bD.cost else self.n
        while self.nfixed < self.n:
            pos = self.nfixed
            if self.n - pos > self.lag and (pos < word_start or self.n - pos >= MAX_HOLD):
                out.append(self._fix(self._label_at(best, pos)))
                continue
            if self.margin is not None:
                labs = {self._label_at(b, pos) for b, h in zip(self.beams, hope)
                        if b.cost < INF and h - best.cost <= self.margin}
                if len(labs) == 1:
                    out.append(self._fix(labs.pop()))
                    continue
            break
        return out

    def flush(self) -> list[int]:
        """区切り文字で残りを全部確定する (区間の終わりの EOS コストも含めて最良を選ぶ)。
        D は単語を打ち切っているときだけ候補になる。"""
        if self.n == 0:
            return []
        t = self.t
        fin = []
        for li, b in enumerate(self.beams):
            if b.cost >= INF or (li == D and not t.trie.terminal[b.node]):
                fin.append(INF)
            else:
                fin.append(b.cost + lm_cost(t, J if li == J else E, b.ctx, 28))
        best = self.beams[min(range(3), key=lambda i: fin[i])]
        out = [self._fix(self._label_at(best, pos)) for pos in range(self.nfixed, self.n)]
        self.reset()
        return out


def load_words(path) -> list[str]:
    """辞書ファイル (1 行 1 語、'#' 以降はコメント) を読む。使えない語は捨てる。"""
    import re
    words = set()
    for line in open(path, encoding="utf-8"):
        w = line.split("#", 1)[0].strip().lower()
        if len(w) >= 4 and re.fullmatch(r"[a-z-]+", w):
            words.add(w)
    return sorted(words)


def load_tables_c(path) -> Tables:
    """export.py が書き出した rg_model_data.c から表を読み戻す (コーパスなしで辞書やゴールデンを作り直すため)。"""
    import re
    src = open(path, encoding="utf-8").read()

    def arr(name):
        m = re.search(rf"{name}(?:\[[^\]]*\])+ = \{{(.*?)\}};", src, re.S)
        return [int(x, 0) for x in re.findall(r"0x[0-9a-f]+|\d+", m.group(1))]

    def scalar(name):
        return int(re.search(rf"{name} = (\d+);", src).group(1))

    t = Tables()
    t.ngram = dict(zip(arr("rg_ngram_keys"), arr("rg_ngram_cost")))
    t.backoff = dict(zip(arr("rg_backoff_keys"), arr("rg_backoff_cost")))
    t.uniform = arr("rg_uniform_cost")
    c = arr("rg_case_cost")
    t.case = [c[0:2], c[2:4]]
    t.start = arr("rg_start_cost")
    t.switch = scalar("rg_switch_cost")
    return t
