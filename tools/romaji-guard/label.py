"""記事テキストを「打鍵どおりの文字列 + 文字ごとの E/J ラベル」に変換する。

- 日本語の連続 (かな・漢字・ー) は pykakasi で読み (ひらがな) にし、打鍵用のローマ字にする → J
- ASCII 英字の連続はそのまま → E (大文字かどうかも保持)
- 英語と日本語の間のスペースは消す (続けて打つ、一番難しいケースにする)
- 数字・記号・英語同士の間のスペースは区切りとして扱い、そこでチャンクを切る

出力するチャンクは [(char, is_upper, label), ...]。char は a-z と '-' のみ。
"""

import json
import random
import re
from pathlib import Path

import pykakasi

_kks = pykakasi.kakasi()

# ローマ字の流派。記事ごとにランダムに選び、片方の書き方に過学習しないようにする。
HEPBURN = {"し": "shi", "ち": "chi", "つ": "tsu", "ふ": "fu", "じ": "ji",
           "しゃ": "sha", "しゅ": "shu", "しょ": "sho", "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
           "じゃ": "ja", "じゅ": "ju", "じょ": "jo", "しぇ": "she", "ちぇ": "che", "じぇ": "je"}
KUNREI = {"し": "si", "ち": "ti", "つ": "tu", "ふ": "hu", "じ": "zi",
          "しゃ": "sya", "しゅ": "syu", "しょ": "syo", "ちゃ": "tya", "ちゅ": "tyu", "ちょ": "tyo",
          "じゃ": "zya", "じゅ": "zyu", "じょ": "zyo", "しぇ": "sye", "ちぇ": "tye", "じぇ": "zye"}

BASE = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "を": "wo",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "di", "づ": "du", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ゔ": "vu", "ゐ": "wi", "ゑ": "we",
    "ぁ": "xa", "ぃ": "xi", "ぅ": "xu", "ぇ": "xe", "ぉ": "xo",
    "ゃ": "xya", "ゅ": "xyu", "ょ": "xyo", "ゎ": "xwa", "ー": "-",
}
DIGRAPH = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo", "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo", "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo", "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo", "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "ぢゃ": "dya", "ぢゅ": "dyu", "ぢょ": "dyo",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo", "ふゅ": "fyu",
    "てぃ": "thi", "でぃ": "dhi", "てゅ": "thu", "でゅ": "dhu", "とぅ": "twu", "どぅ": "dwu",
    "うぃ": "wi", "うぇ": "we", "うぉ": "uxo", "いぇ": "ye", "つぁ": "tsa", "つぃ": "tsi",
    "つぇ": "tse", "つぉ": "tso", "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo",
    "きぇ": "kye", "ぎぇ": "gye", "くぁ": "kwa", "ぐぁ": "gwa",
}


def kata_to_hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def hira_to_romaji(h: str, style: dict, nn_always: bool) -> str:
    table = {**BASE, **DIGRAPH, **style}
    units: list[str] = []
    i = 0
    while i < len(h):
        two, one = h[i:i + 2], h[i]
        if two in table:
            units.append(table[two])
            i += 2
        elif one in table:
            units.append(table[one])
            i += 1
        elif one in "んっ":
            units.append(one)
            i += 1
        else:
            i += 1  # 読みに変換できなかった文字は捨てる
    out = []
    for j, u in enumerate(units):
        nxt = units[j + 1] if j + 1 < len(units) else ""
        if u == "ん":
            out.append("nn" if nn_always or not nxt or nxt[0] in "aiueony" else "n")
        elif u == "っ":
            out.append(nxt[0] if nxt and nxt[0] not in "aiueon-x" else "xtu")
        else:
            out.append(u)
    return "".join(out)


JA = r"ぁ-ゖァ-ヺー一-鿿々"
TOKEN = re.compile(rf"(?P<ja>[{JA}]+)|(?P<en>[A-Za-z]+(?:-[A-Za-z]+)*)|(?P<sp>[ \t]+)|(?P<other>.)", re.S)


def to_chunks(text: str, style: dict, nn_always: bool) -> list[list[tuple[str, bool, str]]]:
    chunks: list[list[tuple[str, bool, str]]] = []
    cur: list[tuple[str, bool, str]] = []
    toks = [(m.lastgroup, m.group()) for m in TOKEN.finditer(text)]

    def flush():
        nonlocal cur
        if cur:
            chunks.append(cur)
        cur = []

    for k, (kind, s) in enumerate(toks):
        if kind == "ja":
            hira = "".join(kata_to_hira(t["hira"]) for t in _kks.convert(s))
            cur += [(c, False, "J") for c in hira_to_romaji(hira, style, nn_always)]
        elif kind == "en":
            cur += [(c.lower(), c.isupper(), "E") for c in s]
        elif kind == "sp":
            prev = toks[k - 1][0] if k > 0 else None
            nxt = toks[k + 1][0] if k + 1 < len(toks) else None
            # 英語と日本語の間のスペースは消して続け打ちにする。それ以外のスペースは区切り。
            if {prev, nxt} != {"ja", "en"}:
                flush()
        else:
            flush()
    flush()
    return chunks


def build(path: Path, seed: int = 0) -> list[dict]:
    rng = random.Random(seed)
    docs = []
    for line in path.open():
        a = json.loads(line)
        style = rng.choice([HEPBURN, KUNREI])
        nn_always = rng.random() < 0.5
        docs.append({"id": a["id"], "chunks": to_chunks(a["text"], style, nn_always)})
    return docs


if __name__ == "__main__":
    for c in to_chunks("Dockerのイメージを作ってPRを出す。kubectlでPodを確認しました", HEPBURN, False):
        print("".join(ch.upper() if up else ch for ch, up, _ in c))
        print("".join(lab for *_, lab in c))
