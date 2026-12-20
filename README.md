# Gemini即訳（Ctrl+C+C）

DeepLと同じ挙動：テキストを選択して Ctrl+C を2回押すと、Gemini APIで翻訳してポップアップ表示します。日本語なら英語へ、それ以外は日本語へ訳します。

## セットアップ（Windows）
1. Python 3.12で依存を入れる: `pip install pyperclip`
2. Gemini APIキーを、同じフォルダの `api_key.txt` の最後の行に1行だけ貼って保存する（キーはチャットに貼らない。このファイルは他人に送らない・公開しない）。環境変数 `GEMINI_API_KEY` でも可
3. 起動: `python gemini_translate.py`（常駐。終了は Ctrl+Shift+Q、またはコンソールで Ctrl+C）
4. 自動起動: `GeminiTranslate.vbs` をスタートアップフォルダ（`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`）に置くと、ログイン時にコンソールなしで起動します。二重起動は自動で防ぎます

## 使い方
- テキストを選択して Ctrl+C を2回押すと、マウスポインタの近くにダークテーマの「翻訳中…」ポップアップが出て、訳文に置き換わります
- Ctrl+Alt+O でPCOT式の範囲指定OCR翻訳：画面が暗くなったら、ゲーム画面などコピーできない文字をドラッグで囲むと、Geminiが読み取って原文と訳文を表示します。Escキーまたは右クリックでキャンセル
- Ctrl+Shift+, で設定画面：特定のゲームやアプリが前面のとき（または起動中ずっと）は翻訳を動かさないよう、除外リストをGUIで編集できます。設定は同じフォルダの `settings.json` に保存されます
- 「訳文をコピー」ボタンで訳文をクリップボードへ。ポップアップの外（デスクトップや他のウィンドウ）をクリックするか、Escキーで閉じます
- 普通に「c」を2回打っても反応しません（Ctrl+C のときだけ）

## 透明性（セキュリティソフト対策）
- ソースコードはこのリポジトリで全公開しています。難読化やexe化はしていません
- キー入力そのものは観測しません。ログに残るのはエラーだけです
- ネットワーク送信先はGoogle Gemini API（`generativelanguage.googleapis.com`）のみで、送るのは選択テキストと、OCR時に囲んだ範囲の画像だけです
- `api_key.txt` と `settings.json` はローカルにだけ置き、リポジトリには含めません
- 画面キャプチャという性質上、セキュリティソフトに誤検知される場合があります。その場合はベンダーへ誤検知報告を出してください
- 全キー・マウス入力の見張り（フック）は使いません。Windows公式のホットキー登録（OCR・設定・終了・Ctrl+Alt+C）と、クリップボード更新の通知によるCtrl+C+C検出（コピー2回）だけを使います

## 注意
- 既定モデルは `gemini-3.5-flash-lite` です。旧 `gemini-2.5-flash` は新規プロジェクトではHTTP 404になる場合があります。別モデルを使う場合は環境変数 `GEMINI_MODEL` で指定してください。
- Gemini API無料枠には回数制限があります。制限に当たったら時間をおいてください。
- 選択テキストはGoogleへ送信されます。パスワード等の機密は選択しないでください。

## DeepLと併用する場合
DeepLデスクトップ版も Ctrl+C+C を使うため、そのままでは両方のポップアップが出ます。併用する場合は、Gemini側を「Ctrl+Cでコピー後、Ctrl+Alt+Cを1回」に切り替えてください（Ctrl+Alt+C自体は通常コピーにならないため）。

```powershell
$env:GEMINI_TRANSLATE_HOTKEY = "ctrl-alt-c"
python gemini_translate.py
```

恒常的に使う場合は `setx GEMINI_TRANSLATE_HOTKEY "ctrl-alt-c"` のあと、新しいターミナルで起動します。DeepL側のショートカットを無効化／変更しても構いません（設定→キーボードショートカット）。
