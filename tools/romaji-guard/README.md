# romaji-guard のモデル作成ツール

ファーム (`src/romaji_guard/`) に載せる英語/ローマ字判定モデルを作る。

```sh
cd tools/romaji-guard
uv run python fetch.py        # Qiita 公式 API v2 から最新 400 記事を取得 → data/articles.jsonl (リポジトリには入れない)
uv run python eval.py         # n-gram の次数・大文字の手がかり・待つ文字数ごとの精度 (Python 実装)
uv run python eval_table.py   # ファームに載せる形 (量子化・枝刈りした表 + 早期確定) での精度と待ち文字数
uv run python export.py       # 全記事で学習し src/romaji_guard/rg_model_data.c と tests/romaji_guard/golden.txt を生成
make -C ../../tests/romaji_guard test   # C 実装が Python 実装と一致するか
```

- `label.py`: 記事テキストを打鍵どおりのローマ字にして、文字ごとに E (英語) / J (日本語) のラベルを付ける
- `hmm.py`: 文字 n-gram (Witten-Bell) + 2 状態 HMM の学習と評価用デコーダ
- `table_model.py`: ファーム用の表の作り方と、C 実装と同じ挙動の整数デコーダ (C を変えたらここも直す)

コーパスの記事本文は著作権法 30 条の 4 (情報解析) の範囲で使っている。本文やそこから作った例文はリポジトリに入れない
(ゴールデンテストの入力は自作の例文とランダム文字列)。
