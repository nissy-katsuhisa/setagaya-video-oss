# 丸見え世田谷区議会

世田谷区議会の公開資料を手元に保存し、Claude Codeで縦型解説動画の構成案を作るツールです。

**情報取得 → 分野分け → 論点整理 → ペルソナ作成 → 構成案作成 → 動画制作**

## はじめ方

GitとPython 3.10以上を用意し、リポジトリをクローンします。[Claude Codeをインストールしてログイン](https://code.claude.com/docs/)してから、クローン先で起動します。

```sh
git clone https://github.com/nissy-katsuhisa/setagaya-video-oss.git
cd setagaya-video-oss
python -m pip install -r requirements-collect.txt
claude
```

Claude Codeで、次のように依頼します。

> 最新の世田谷区議会の公式資料を収集し、CLAUDE.mdの手順で、動画の構成案まで作って。

[CLAUDE.md](CLAUDE.md) に収集、構成案の保存・検証、切り抜きの手順があります。

### ダッシュボードを開く

FFmpegとffprobeをPATHに入れ、サンプルをビルドします。

```sh
python build.py
python serve.py
```

[localhost:8765](http://localhost:8765/) のダッシュボードで制作フローと動画を開けます。動画は12本ずつ表示され、各カードから構成書と動画を確認できます。同梱サンプルは架空の質疑を使った字幕付き動画です。

## 世田谷区議会の公式資料を保存する

収集だけ行う場合は、依存をインストールしたフォルダで次を実行します。

```sh
python collect.py
```

`collect.py` は最新の定例会を公式サイトから特定し、公開されている日程、質問項目、審議結果・質問答弁要旨、速報会議録のPDF、正式会議録、速報・議員別の録画一覧を一度に取得します。保存先は `local/collection/latest/` です。公式資料の原本と抽出テキストは `sources/` に保存します。

| ファイル | 内容 |
| --- | --- |
| `questions.csv` | 質問項目、発言者、質問種別、公式リンク |
| `speeches.csv` | 正式会議録の発言、発言者、発言アンカーへの公式リンク |
| `recordings.csv` | 開催日ごとの録画IDと配信ページ。元MP4を保存した場合は保存先、尺、SHA-256 |
| `sources.json` | 取得元、取得時刻、保存先、SHA-256、正式会議録が見つからなかった日、取得失敗 |

開催日と録画IDを指定すると、制作に使う元MP4も保存できます。次は2026年9月17日の原田竜馬議員の録画です。`--date` と `--video-id` は複数回指定でき、`--out` で保存先を選べます。

```sh
python collect.py --date 2026-09-17 --video-id 11244
```

開催日を指定した場合の保存先は `local/collection/2026-09-17/` などです。元MP4は `videos/<開催日>/<録画の種類とID>/original.mp4` に保存します。MP4の保存時はFFmpegとffprobeで映像・音声を確認します。録画と会議録の発言時刻は、元音声を確認してから切り抜き設定に入れます。

収集台帳をダッシュボードで見るには、収集後に `python build.py local/collection/latest/catalog.json` を実行して保存データを開きます。`python build.py` を実行するとサンプル表示に戻ります。

## Claude Codeで動画の構成案を作る

Claude Codeは `editorial.py prepare` で公式資料の抜粋をまとめ、構成案を `result.json` に書き、`editorial.py finish` で検証・保存します。「再開発に絞って構成案を作って」のようにテーマも指定できます。同じ資料とルールであれば、保存済みの構成案を再利用します。

| ファイル | 内容 |
| --- | --- |
| `topics.csv` | 対象の全質問に付けた主分野・論点タグと公式資料へのリンク |
| `storyboard.md` | 選定理由、論点、視聴者ペルソナ、場面ごとの画面文字・映像・音声・根拠 |
| `cuts.json` | 照合済みの元MP4区間と、その元録画へのリンク |
| `input.json` / `prompt.md` / `schema.json` / `result.json` | 入力資料と構成案の再検証に使うファイル |

答弁を裏づけられる資料が揃うまで、回答の場面は資料待ちで出力します。正式会議録と公式の質問・答弁要旨を優先し、速報会議録の抜粋は参考資料として示します。ペルソナは視聴者の関心を考えるための仮説です。公開前に構成案を公式資料の全文と照合してください。

### 元映像の切り抜き区間を登録する

素材を用意したら、元映像と原音を確認し、`local/verified.json` に区間を登録します。質問IDは `input.json`、録画IDは `recordings.csv` の `id` 列を参照します。まず `prepare` を実行すると質問IDを確認できます。`answer` の区間を入れる場合も、対象の議員別録画IDを指定します。

```json
{
  "clips": [
    {
      "id": "question-01",
      "question_id": "Q1474c11bea1d",
      "recording_id": "archive-11244",
      "role": "question",
      "speaker": "原田竜馬議員",
      "start_s": 194.68,
      "end_s": 226.55
    }
  ]
}
```

例は2026年9月17日の原田竜馬議員の録画を基準としたものです。手元の元録画と照合したら、Claude Codeに「9月17日の給食室の質疑を、`local/verified.json` を使って `local/editorial/school-lunch` にまとめて」と依頼できます。構成案ができたら、切り抜きを書き出します。

```sh
python render.py local/editorial/school-lunch/cuts.json local/editorial/school-lunch/excerpts.mp4
```

元MP4のSHA-256、映像・音声、再生時間、指定区間を検証します。構成案に採用された区間だけが `cuts.json` に入ります。質問・答弁の両区間が揃った場合は `verified_clips`、照合待ちがある場合は `draft_waiting_materials` です。`render.py` が書き出すのは原音の切り抜きをつないだMP4です。図解やナレーションは構成書に沿って制作します。

## ナレーションを作る

Gemini APIキーは環境変数 `GEMINI_API_KEY` または `~/.config/gemini/api_key` に設定します。ファイルにはキーだけを1行で保存します。FFmpegをPATHに入れ、台本をUTF-8で保存してから実行します。

```sh
python gemini_tts.py --text-file local/narration.txt --output local/narration.wav
```

既定は `gemini-3.8-flash-tts` の Leda です。モデルと声は `--model`・`--voice`、速度は `--tempo` で指定できます。WAVは48 kHz・モノラルで書き出します。確認済みのWAVは再編集で使い回せます。

## 自分の素材を使う

FFmpeg 5.1以上とffprobeをPATHに入れます。書き出しにはlibx264を含むFFmpegが必要です。`examples/catalog.json` を参考に、別のフォルダにカタログと素材を置きます。カタログには動画・資料の相対パスを指定します。資料はMarkdown、JSON、CSV、テキストに対応します。カタログと切り抜き設定はUTF-8で保存します。BOM付きのUTF-8も読み込めます。

```sh
python render.py examples/cuts.json examples/demo.mp4
python build.py examples/catalog.json
python serve.py
```

`render.py` は照合済みのローカル録画から指定区間を切り出し、縦型のMP4につなぎます。設定ファイルを差し替えれば、ご自身の素材でも使えます。

`.claude/skills/` にClaude Code用の構成・デザインスキルがあります。サンプルの元映像を作り直す場合はPillowを用意し、`python examples/make_demo_source.py --font <日本語フォントのパス>` を実行します。

## ライセンスと出典

本プロジェクトのコードとドキュメントは [MIT License](LICENSE) を採用しています。リポジトリには架空の質疑を使ったサンプルを同梱しています。公式資料と元録画は実行時に `local/` に保存します。取得元と利用条件は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。
