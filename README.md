# Gemini即訳（Ctrl+C+C）

DeepLと同じ挙動：テキストを選択して Ctrl+C を2回押すと、Gemini APIで翻訳してポップアップ表示します。日本語なら英語へ、それ以外は日本語へ訳します。

## セットアップ（Windows）
1. Python 3.12で依存を入れる: `pip install pynput pyperclip`
2. Gemini APIキーを、同じフォルダの `api_key.txt` の最後の行に1行だけ貼って保存する（キーはチャットに貼らない。このファイルは他人に送らない・公開しない）。環境変数 `GEMINI_API_KEY` でも可
3. 起動: `python gemini_translate.py`（常駐。終了は Ctrl+Shift+Q、またはコンソールで Ctrl+C）
4. 自動起動: `GeminiTranslate.vbs` をスタートアップフォルダ（`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`）に置くと、ログイン時にコンソールなしで起動します。二重起動は自動で防ぎます

## 使い方
- テキストをドラッグ選択（または単語をダブルクリック）すると、小さな「G 翻訳」ボタンが出ます。クリックすると選択範囲を翻訳します。ボタンは約3.5秒で消え、他の場所をクリックしても消えます。ドラッグ操作全般で出ることがありますが、コピーできるテキストがなければ何も起きません。無効化は環境変数 `GEMINI_TRANSLATE_SELECTION_ICON=0`
- テキストを選択して Ctrl+C を2回押すと、マウスポインタの近くにダークテーマの「翻訳中…」ポップアップが出て、訳文に置き換わります
- Ctrl+Shift+O でPCOT式の範囲指定OCR翻訳：画面が暗くなったら、ゲーム画面などコピーできない文字をドラッグで囲むと、Geminiが読み取って原文と訳文を表示します。Escキーまたは右クリックでキャンセル
- Ctrl+Shift+, で設定画面：特定のゲームやアプリが前面のとき（または起動中ずっと）は翻訳を動かさないよう、除外リストをGUIで編集できます。設定は同じフォルダの `settings.json` に保存されます
- 「訳文をコピー」ボタンで訳文をクリップボードへ。ポップアップの外（デスクトップや他のウィンドウ）をクリックするか、Escキーで閉じます
- 普通に「c」を2回打っても反応しません（Ctrl+C のときだけ）

## 注意
- 既定モデルは `gemini-3.5-flash-lite` です。旧 `gemini-2.5-flash` は新規プロジェクトではHTTP 404になる場合があります。別モデルを使う場合は環境変数 `GEMINI_MODEL` で指定してください。
- Gemini API無料枠には回数制限があります。制限に当たったらDeepLと併用してください。
- 選択テキストはGoogleへ送信されます。パスワード等の機密は選択しないでください。

## DeepLと併用する場合
DeepLデスクトップ版も Ctrl+C+C を使うため、そのままでは両方のポップアップが出ます。併用する場合は、Gemini側を「Ctrl+Cでコピー後、Ctrl+Alt+Cを1回」に切り替えてください（Ctrl+Alt+C自体は通常コピーにならないため）。

```powershell
$env:GEMINI_TRANSLATE_HOTKEY = "ctrl-alt-c"
python gemini_translate.py
```

恒常的に使う場合は `setx GEMINI_TRANSLATE_HOTKEY "ctrl-alt-c"` のあと、新しいターミナルで起動します。DeepL側のショートカットを無効化／変更しても構いません（設定→キーボードショートカット）。
