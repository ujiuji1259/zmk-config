# romaji-guard のモデル作成ツール

ファーム (`src/romaji_guard/`) に載せる英語/ローマ字判定モデルを作る。

評価結果 (精度・待ち時間・人が直す手間) は [EVALUATION.md](EVALUATION.md) にまとめてある。

```sh
cd tools/romaji-guard
uv run python fetch.py        # Qiita 公式 API v2 から最新 400 記事を取得 → data/articles.jsonl (リポジトリには入れない)
uv run python eval.py         # n-gram の次数・大文字の手がかり・待つ文字数ごとの精度 (Python 実装)
uv run python eval_table.py   # ファームに載せる形 (量子化・枝刈りした表 + 早期確定) での精度と待ち文字数
uv run python export.py       # 全記事で学習し src/romaji_guard/rg_model_data.c を生成 (続けて gen_dict.py も実行)
uv run python gen_dict.py     # words.txt (英単語辞書) から rg_dict_data.c と tests/romaji_guard/golden.txt を生成。コーパス不要
uv run python eval_dict.py    # 辞書のボーナスごとの精度・待ち文字数と、自作例文での判定
uv run python eval_effort.py  # 人が直す回数と打鍵数 (手動で切り替える場合・かなのままの場合と比べる)
make -C ../../tests/romaji_guard test   # C 実装が Python 実装と一致するか
```

- `label.py`: 記事テキストを打鍵どおりのローマ字にして、文字ごとに E (英語) / J (日本語) のラベルを付ける
- `hmm.py`: 文字 n-gram (Witten-Bell) + 2 状態 HMM の学習と評価用デコーダ
- `table_model.py`: ファーム用の表の作り方と、C 実装と同じ挙動の整数デコーダ (C を変えたらここも直す)
- `words.txt`: 英単語辞書。ローマ字としても読める綴り (kubernetes = く・べ・ね・て・す など) を英語と判定させたい語を足す

## 英単語辞書

HMM に 3 つ目の状態「辞書の単語をなぞっている (D)」を足している。D は英語の言語モデルで文字を出しつつトライ木をなぞり、
単語を最後まで打つと 1 文字あたり `DICT_BONUS` のボーナスが付く (途中で外れたら付かない)。
単語の 3 文字目以降、打ち切ればボーナスで最良になり得る間は、その単語の文字は確定を待つ (lag 3 を超えて待つ)。
強制ではなくボーナスなので、前後の文脈が強く日本語なら日本語のまま。

語を足したら `uv run python gen_dict.py` を実行してコミットする (CI が生成物の古さを確認する)。
日本語の中によく出る綴り (node = の・で、todo = とど など) は日本語の判定を壊すので入れない。
学習コーパスが手元にあれば gen_dict.py が警告する。

コーパスの記事本文は著作権法 30 条の 4 (情報解析) の範囲で使っている。本文やそこから作った例文はリポジトリに入れない
(ゴールデンテストの入力は自作の例文とランダム文字列)。
