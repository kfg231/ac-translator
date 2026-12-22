# AC Translator
Ancient Cities の翻訳modをLLMで翻訳する GUI (Python 3.13 + PySide6-Essentials, uv)。使い方と保存先は README.md。

## 構成
- src/ac_translator/core: loc_file(無損失I/O) classify validate code(C風コードの検査) project(状態判定) snapshot(版差分/UG形式) store(SQLite) apply
- llm: client(OpenAI/Anthropic互換, httpx直呼び) translate(Translator.run / repair)
- 並列実行は Translator の ThreadPoolExecutor(最大並列数)。RPM は llm/limiter.py の Limiter が HTTP 送信(再送含む)ごとに制御し、上限が近いと並列数を下げる。MainWindow が1つ持ち続ける
- バッチは項目単位で分割し、原文は途中で切らない(Translator._batches)
- 「デフォルトに戻す」は接続の設定(方式・Base URL・キー・モデル)を変えない。キーの全削除は settings.delete_all_api_keys(自アプリ分だけ。テストは偽の win32cred で)
- 設定項目を足すときは settings.py、settings_tab の show_defaults / apply_to_settings、i18n_en.py をそろえる
- Base URL の入力の揺れは llm/client.py の normalize_base_url で吸収する(新しい形は tests/test_llm.py の test_base_url_variants に追加)
- 追加の JSON(Settings.extra_body、入力した文字列のまま保存)は llm/client.py の parse_extra_body で検査し、生成リクエストの本文にだけ足す(モデル一覧には足さない)。接続の設定なのでデフォルトに戻しても残す
- ui: main_window items diff_tab settings_tab dialogs workers
- 更新差分の比較元は、版が増えたら直前の版に選び直す(読み込みのたびに英語原文を自動保存するため)

- ポータブル版: データはアプリのフォルダ内の data/(ソース実行はリポジトリ直下)。保存先は settings.data_dir、旧 %APPDATA% からのコピーは prepare_data_dir。dist/ACTranslator/data があると spec がビルドを止める

## 守ること
- ゲーム本体には書き込まない。実modでの確認はコピーに対して行う。
- .loc は「読んでそのまま書く」がバイト一致。str.splitlines は使わない。
- LLMにキーは渡さない(短いIDと値だけ)。
- PySide6 と PySide6-Essentials を混在させない(片方を外すとDLLが欠ける。`uv sync --reinstall-package pyside6-essentials` で直る)。

## 表示言語
- 画面とメッセージの文字列は日本語で `T("…{0}…").format(x)` (定数は `N_()`、表示側で `T()`)。英語は `i18n_en.py` に追加。漏れは tests/test_i18n.py が落ちる。
- 言語は起動時に決定(設定 ui_language / 環境変数 ACTRANSLATOR_LANG)。f-string は使えない。
- LLM へは短い原文(3語以下)にだけ context(ファイルとキー)を添える。

## コマンド
- `uv run pytest` (test_real_files はインストール済みゲームを読み取り専用で使用)
- `uv run pyinstaller --noconfirm --clean ac-translator.spec`

## 未確認(実機+実APIでユーザーと確認する)
- ゲームが `##` をどう扱うか、日本語の語順にしたコード項目が表示できるか、Log.txt のコンパイルエラー
- Japanese mod の Language.h は英語版と同一(冠詞関数あり)。プロンプトで冠詞呼び出しの削除を指示している
