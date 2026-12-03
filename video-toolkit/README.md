# 議会動画の制作キット

導入先のルートでコマンドを実行します。Python 3.10以上とFFmpeg 5.1以上（ffprobe、libx264込み）をPATHに入れます。

```sh
python -m pip install -r video-toolkit/requirements.txt
python video-toolkit/make_video.py video-toolkit/examples/video-plan.json local/demo.mp4
```

サンプルは架空の質疑です。同梱の俯瞰映像にテーマの図形を重ね、図解、焼き付け字幕、付属音声、質問と答弁の映像を本番と同じ処理で合成します。APIキーやブラウザの起動は不要です。カメラや3Dモデルを新しく作る場合は [冒頭テンプレートの編集手順](.claude/skills/council-video-design/references/setagaya-opening/README.md) も使えます。

## 資料を取得して構成案を作る

```sh
python video-toolkit/collect.py --date 2026-09-17 --video-id 11244
python video-toolkit/editorial.py prepare --data local/collection/2026-09-17 --topic 給食室 --out local/editorial/school-lunch
```

`collect.py` は `--date` を省略すると最新の定例会を対象にします。`--video-id` で指定した公開録画を取得して、映像・音声・サイズ・ハッシュを照合します。取得先は `local/collection/` です。

| 出力 | 内容 |
| --- | --- |
| `questions.csv` | 質問項目、発言者、質問種別、公式リンク |
| `speeches.csv` | 正式会議録の発言、発言者、発言アンカーへの公式リンク |
| `recordings.csv` | 録画ID、配信ページ、保存した元MP4の尺とSHA-256 |
| `sources.json` | 取得元、取得時刻、保存先、取得状況 |

`prepare` が作った `input.json` の質問IDと、`recordings.csv` の録画の `id` を使います。元録画と会議録を照合し、次の形式で `local/verified.json` に記録します。質問と答弁を1件以上ずつ登録してください。開始と終了は元MP4の秒です。

```json
{
  "clips": [{
    "id": "question-01",
    "question_id": "Q1474c11bea1d",
    "recording_id": "archive-11244",
    "role": "question",
    "speaker": "原田竜馬議員",
    "start_s": 194.68,
    "end_s": 226.55
  }]
}
```

`prepare` に `--verified local/verified.json` を追加して入力を更新し、Claude Codeに `prompt.md` と `schema.json` から `result.json` を作らせます。

```sh
python video-toolkit/editorial.py finish --out local/editorial/school-lunch
```

`finish` は `storyboard.md`、`topics.csv`、`cuts.json`、初回の `video-plan.json` を作ります。構成や採用素材を変えるときは既存の制作プランを照合して更新するか、新しい `--out` を使います。書き出しは元映像の質問・答弁が揃った `verified_clips` の構成を対象とします。

## ナレーションと完成動画

付属の [.env.example](.env.example) を導入先の `.env` にコピーし、Geminiキーを設定したうえで、下の手順で値をシェルに読み込みます。キーを `~/.config/gemini/api_key` に1行で保存する従来の設定も使えます。`GEMINI_API_KEY` は任意の音声合成工程で使います。

```sh
set -a
. ./.env
set +a
python video-toolkit/gemini_tts.py --text-file local/hook.txt --output local/editorial/school-lunch/hook.wav
```

各ナレーション場面の `narration` にWAVを設定し、映像と字幕を [サンプルの制作プラン](examples/video-plan.json) と同じ形式に整えます。ナレーションの長さに合わせて場面の実際の尺が決まります。冒頭は同梱の俯瞰を5秒使い、読み上げが長い場合は最後のフレームを保持します。必要に応じて台本を短くします。

| 項目 | 指定する内容 |
| --- | --- |
| `title`、`cuts` | テーマ名、照合済み区間を保存したJSON |
| `hook` | 冒頭の見出し、WAV、同じ俯瞰の上で動かす `motif` |
| `question` と `answer` | `cuts.json` に登録済みの `clip_id` |
| `explanation` | 見出し、WAV、`diagram` の `label` と `icon` を1〜3個 |
| `subtitles` | 場面の開始からの秒数 `start_s`・`end_s` と `text`。議会場面では実際に照合した発話を使います。氏名表示を避けるには `subtitle_position` を `top` にできます。 |

`motif`・`icon` は `road`、`person`、`tray`、`building`、`coin`、`document` から選べます。最初は `hook` → `question`、以降は解説と答弁を並べ、最後は `answer` にします。ファイルパスは各JSONからの相対パスです。字幕を省略したナレーション場面では `narration_text` が字幕になります。長い台本は読みやすい長さに分割してください。

```sh
python video-toolkit/make_video.py local/editorial/school-lunch/video-plan.json local/editorial/school-lunch/final.mp4
```

本番は日本語フォントを自動で探します。必要に応じて `--font` または `VIDEO_FONT` で指定してください。同梱のサンプル書体はサンプル向けの字だけを収録しています。出力は1080×1920、30fpsのH.264と48 kHzのAACです。質問・答弁の切り出しには既存の `render.py` を使い、完成動画は最後の答弁の区間で終了します。出典と日付は構成書・概要欄に置き、画面の文字は必要なものに絞ります。
