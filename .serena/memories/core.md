# AC Translator
Ancient Cities の翻訳modをLLMで翻訳する GUI (Python 3.13 + PySide6-Essentials, uv)。使い方と保存先は README.md。

## 構成
- src/ac_translator/core: loc_file(無損失I/O) classify validate code(C風コードの検査) project(状態判定) snapshot(版差分/UG形式) store(SQLite) apply
- llm: client(OpenAI/Anthropic互換, httpx直呼び) translate(Translator.run / repair)
- ui: main_window items diff_tab settings_tab dialogs workers

## 守ること
- ゲーム本体には書き込まない。実modでの確認はコピーに対して行う。
- .loc は「読んでそのまま書く」がバイト一致。str.splitlines は使わない。
- LLMにキーは渡さない(短いIDと値だけ)。
- PySide6 と PySide6-Essentials を混在させない(片方を外すとDLLが欠ける。`uv sync --reinstall-package pyside6-essentials` で直る)。

## コマンド
- `uv run pytest` (test_real_files はインストール済みゲームを読み取り専用で使用)
- `uv run pyinstaller --noconfirm --clean ac-translator.spec`

## 未確認(実機+実APIでユーザーと確認する)
- ゲームが `##` をどう扱うか、日本語の語順にしたコード項目が表示できるか、Log.txt のコンパイルエラー
- Japanese mod の Language.h は英語版と同一(冠詞関数あり)。プロンプトで冠詞呼び出しの削除を指示している
