"""Qiita の公式 API (v2) から日本語技術記事を取得して data/articles.jsonl に保存する。

本文はコードブロック・インラインコード・URL を除いたプレーンテキストにする。
"""

import json
import re
import time
from pathlib import Path

import requests

OUT = Path("data/articles.jsonl")
UA = {"User-Agent": "romaji-hmm-research/0.1 (personal accuracy experiment)"}


def clean_markdown(md: str) -> str:
    md = re.sub(r"```.*?```", "\n", md, flags=re.S)
    md = re.sub(r"~~~.*?~~~", "\n", md, flags=re.S)
    md = re.sub(r"`[^`\n]*`", " ", md)
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"<[^>]+>", " ", md)
    md = re.sub(r"https?://\S+", " ", md)
    return md


def fetch_qiita(pages: int) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        r = requests.get(
            "https://qiita.com/api/v2/items",
            params={"per_page": 100, "page": page},
            headers=UA,
            timeout=30,
        )
        r.raise_for_status()
        for it in r.json():
            out.append({"source": "qiita", "id": it["id"], "title": it["title"],
                        "text": clean_markdown(it["body"])})
        time.sleep(2)
    return out


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    arts = fetch_qiita(4)  # Zenn は公式 API ではないので使わない
    with OUT.open("w") as f:
        for a in arts:
            if a["text"].strip():
                f.write(json.dumps(a, ensure_ascii=False) + "\n")
    print(f"saved {len(arts)} articles -> {OUT}")


if __name__ == "__main__":
    main()
