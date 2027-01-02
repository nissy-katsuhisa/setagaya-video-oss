# 杉並区議会リールの改善ループ

対象は Instagram の `@marumie_suginamikugikai`。計測は既存の Cloudflare Worker `setagaya-social-ledger` とその Cron が担当する。Codex Cloud は本番 D1 を読み、`local/publishing/social.sqlite3` に同期する。計画日の公開には Meta 公式 API を使う。

以下はリポジトリのルートで実行する。Python 3.10以上、SQLite 3.35以上が必要。動画制作には [制作キット](README.md) の依存関係、FFmpeg、FFprobe、日本語フォントを用意する。

## 本番 D1 を確認する

Cloudflare ダッシュボードの **My Profile → API Tokens → Create Token** で、既存 D1 の属するアカウントに絞った **Account / D1 / Read** のトークンを作る。既存 Worker の D1 binding と **Storage & databases → D1** で対象の DB を照合する。トークンは Codex の **Settings → Codex Cloud → Environments → 対象環境 → Secrets** に保存し、同じ環境の変数として2つの ID を設定する。画面のラベルが異なる場合は、対象環境の環境変数とシークレットの設定を開く。

| 変数 | 値 |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | 上記の D1 読み取り用シークレット |
| `CLOUDFLARE_ACCOUNT_ID` | 既存 D1 の Cloudflare アカウント ID |
| `CLOUDFLARE_D1_DATABASE_ID` | 既存の本番 D1 の DB ID |

```sh
codex login status
python video-toolkit/instagram_loop.py d1-schema --d1-api
python video-toolkit/instagram_loop.py baseline --d1-api
```

Codex CLI が未ログインなら同じ Cloud で `codex login --device-auth` を開始し、表示された URL をブラウザーで開いて、その場で発行された有効なコードを入力する。D1 REST API の認証には Cloudflare トークンが必要。

既存 Worker の本番 D1 では、`accounts` と `instagram_content` で対象アカウントと公開済みリールを特定する。Instagram が返した公開時刻とメディア ID を使い、`instagram_media` を経由して `posts` と `metric_snapshots` に紐づけ、同じ観測時刻・取得元の `instagram_reel_metrics` から離脱率を取得する。直接測定した杉並区への投稿別リーチが本番スキーマにないため、この項目は欠測になる。アカウント名を `posts` に持つスナップショット形式にも対応する。構成が異なる場合は `d1-schema` で列を確認し、以下の列を返す単一の読み取りクエリを `local/publishing/d1-observations.sql` に置いて、`--d1-query local/publishing/d1-observations.sql` を `baseline`、`sync`、`cycle` に追加する。

| 出力列 | 出力内容 |
| --- | --- |
| `account_username`、`media_id` | 本番データ上の実アカウント名と Instagram メディア ID。桁落ちを防ぐため ID は SQL の `CAST(... AS TEXT)` で返す |
| `published_at` | Instagram が返した確認済み公開時刻。タイムゾーン付き ISO 8601。予約時刻やタスク完了時刻からの推定行はクエリで除く |
| `source`、`observed_at` | 観測元と実観測時刻。取得元を統合したラベルは使わない。未計測の投稿の観測時刻は NULL |
| `hook_skip_rate` | 冒頭3秒の離脱率。0〜100の百分率。元データが0〜1ならクエリで100倍する |
| `reach`、`suginami_reach` | 投稿別リーチと、直接測定できた杉並区への投稿別リーチ。地域別のアカウント集計は転用せず、直接値がなければ NULL |
| `permalink`、`title`、`distribution` | 取得できる場合の投稿URL、題材、自然配信・広告などの区分 |

クエリ側でも Instagram の公開済みリールに絞る。出力のアカウント名はさらにプログラム側で照合される。観測時刻はすべてタイムゾーン付きの ISO 8601 とする。既存の Wrangler 認証と設定で読む場合は次の形式を使う。

```sh
python video-toolkit/instagram_loop.py baseline \
  --wrangler-database 既存のbinding名 --wrangler-config /path/to/existing/wrangler.toml
```

`baseline` は必要に応じて同期し、過去60日の24時間窓、72時間窓、同じ取得元で両方そろう投稿数を KPI と取得元ごとに出力する。仮説の登録は行わない。既存のローカル台帳がある場合はバックアップを確保してから使う。同じテーブルと列を持つ台帳はそのまま開き、追加テーブルを作成する。回収した旧台帳の列が異なる場合は、コピー上で照合・移行を行う。元のファイルに対する自動置換は行わない。

## 議題、参考リール、制作

Cloudの定期運用は毎日JSTに `instagram_run.py ... cycle --daily --minutes-topics 候補JSON` を実行し、同期と過去分の評価を先に行う。当日枠が空いていれば、仮説一つと当日公開用のリール1本を登録する。登録済みの枠はその計画を使い、翌日の枠は翌日に計画する。再実行は同じ日の登録済み計画を返す。 `--anchor YYYY-MM-DD` を指定した場合は、その日から日次計画を開始する。以下の `instagram_loop.py` の録画付き運用では、従来の2日おきの計画を再現できる。

新規企画では[V2スキルの冒頭の設計手順](.claude/skills/suginami-reel-v2/SKILL.md#1-一つの問いを決める)に従い、仮説と構成を登録する前にフックを比べる。議題に関心がある人の外まで、その生活場面が起こり得ると感じる人を考える。使う第一声、どんな人まで関心を持ち得るか、出典に基づく答えを返す場面を構成に記録する。対象が広がる見立てと実測は分ける。

```sh
python video-toolkit/instagram_loop.py cycle --d1-api
python video-toolkit/instagram_loop.py instructions 実験ID
```

従来の録画付き制作を再現する場合は `local/publishing/suginami-topics.json` に、[杉並区議会の会議録](https://suginami.gijiroku.com/voices/voices/g08v_search.asp) と [公式録画](https://suginami.gijiroku.com/voices/g07_Video_Search.asp) で照合した候補を用意する。次回分も含めて、未使用の異なる議題が2件以上必要。候補順に採用する。各 `topic_id` には `editorial.py prepare --ward suginami` が生成した質問 ID を使う。

```json
{"topics":[{"topic_id":"照合した質問ID","title":"議題名","sources":["該当する公式会議録URL","該当する公式録画URL"]}]}
```

`local/reel-analysis/*/analysis.json` は制作前に読まれる。既存分析は残し、必要な場合は採用候補の観察を下の形式に正規化する。ライブラリが空、または変更候補が見つからない場合は、既存の制作条件から対応済みの字幕設定を1つ変えて進める。参考リールの再生数は比較の計測値には入らない。

```json
{
  "url": "https://www.instagram.com/reel/DgPUwGRBlMg/",
  "observations": [
    {"variable":"hook_caption_color","start_s":0.4,"observation":"冒頭0.4秒の黄色い字幕","value":"yellow"}
  ]
}
```

従来方式の字幕サイズの観察には `hook_caption_scale` または `body_caption_scale` と `"value":"110%"` を使う。開始秒に加えて終了秒を記録する場合は `end_s` を入れる。Cloudの提案には字幕以外の観察も使える。観察した内容を `observation` に記録し、必要なら `variable` に識別子を付ける。

### 参考リールの全編を台本に使う

参考動画のURLやファイルを受け取ったら [杉並リールの参考動画登録スキル](.claude/skills/suginami-reel-reference/SKILL.md) を使う。確認した分析JSONは `instagram_cloud.py --secret-stdin reference-add` で、非公開の `reel-analysis/<識別子>/analysis.json` に登録する。次の新規制作では登録時刻が新しい順に観察を `context.references` に渡し、全編構成は最大3本を `context.reference_structures` に入れる。仮説には観察できた工夫から題材に合う変更を一つ選び、その理由と計測する指標を記録する。投稿の反応は杉並アカウントの実測を使う。構成では、仮説で選んだ変更と公式資料に基づく答えから、場面の役割と秒数を決める。

`hook_analysis` には時刻つきのフックと答え、視聴者が感じそうな問いと続きを見る理由、別の題材に移せる型を記録する。公開再生数・視聴維持率・コメント・比較のうち確認できた資料は `evidence` に入れ、他の要因と未確認の計測を残す。この分析は参考の構成と一緒に新規仮説の入力と `production.json` に渡る。新規制作では、型を当日の視聴者が迷う場面へ置き換え、公式資料で確認した答えをどのカットで返すか決める。

ユーザー指定または確認済みの参考リールを追加するときは、見られる本編を開いて全編を確認する。手元の閲覧用ファイルを使う場合は `python video-toolkit/instagram_reference.py measure 参考動画.mp4` で映像尺と画面の変化候補を測る。場面転換の検出値は視聴箇所の目安に使い、場面の役割は映像・字幕・発話から確認する。既存の `analysis.json` に `structure` を追加し、`duration_s`、必要に応じて `visual_changes_s`、全編を区切る `beats` を記録する。各場面に `start_s`、`end_s`、`role`、`summary` を入れる。役割は `hook`、`answer`、`context`、`evidence`、`example`、`caveat`、`close`。冒頭の `hook` から最終秒までの時刻をつなげ、答えを初めて具体的に伝える箇所を `answer` とする。 `python video-toolkit/instagram_reference.py check 非公開のanalysis.json` で確認する。共有するのは公開URLと観察結果。参考映像そのもの・音楽・セリフは制作素材に使わない。

通常の新規V2計画では、全編を確認した構成が `context.reference_structures` に入り、登録時に当日の `production.json` へ引き継がれる。台本作成時に `package.json` の `story_plan` へ `reference_url`、`target_s`、尺を決めた `rationale`、`beats` を入れる。各場面に `role`、`seconds`、`summary` を記録し、冒頭・答え・根拠を含む全体の秒数を目標尺に揃える。参考の秒数や順番は、杉並の題材に必要な説明や、今回検証する条件に合わせて調整する。独立審査では、答えのあとに根拠や条件が理解できるか、発話と字幕の尺に無理がないかを完成MP4で確認する。全編が見られなかった参考は、確認できた観察を残し、目標尺の根拠には使わない。

1. 杉並の公式資料と録画を照合し、既存制作キットの収集フォーマットでローカルに保存する。既存の自動収集 `collect.py` は世田谷区向け。杉並の収集済み素材を渡し、`editorial.py prepare --ward suginami --data local/collection/… --topic … --verified local/… --out local/editorial/…` と `editorial.py finish --out local/editorial/…` を再利用する。
2. 各計画の `production.json` に沿って構成と音声を用意する。質問・答弁は照合済みの元録画を使い、出典と区間を残す。制作プランの `opening_video` に権利を確認した杉並の冒頭映像、必要な場合は `music_and_map_credits` にクレジットを指定する。日本語の字幕が指定サイズで収まるよう読み返す。
3. `python video-toolkit/instagram_loop.py render 計画ID local/editorial/…/video-plan.json --producer 制作セッションID` を2本に実行する。両動画に同じ変更が焼き付けられ、適用済みプランと MP4 メタデータに実験 ID・計画 ID・変更前後が残る。
4. 別のレビュー担当が、公式資料・構成書・適用済みプラン・完成動画を照合する。答弁の文脈、変更点が実際に出ている場面、音声と字幕、権利・出典、再生を確認する。レビュー結果には `reviewer`、レンダーが返した `plan_sha256` と `video_sha256`、`checks` の `official_facts`・`treatment`・`playback`（各真偽値）、具体的な `notes` を入れる。`python video-toolkit/instagram_loop.py review 計画ID local/…/review.json` が `ready` を返した完成物を既存の投稿フローへ渡す。

既存投稿フローの完了時に、計画 ID と公開済み Instagram メディア ID を対応づける。フローが公開 URL のみ返す場合はその URL を D1 の確認済み URL と照合できる。タイトルでの推定は行わない。

```sh
python video-toolkit/instagram_loop.py bind 計画ID InstagramメディアID
python video-toolkit/instagram_loop.py bind 計画ID --permalink https://www.instagram.com/reel/SHORTCODE/
python video-toolkit/instagram_loop.py evaluate
```

定期実行では `local/publishing/instagram-publications/` に1計画1ファイルで `{"plan_id":"…","media_id":"…"}` または `{"plan_id":"…","permalink":"https://…"}` を書く。D1 にまだ届いていなければ、次回の `cycle` で再照合する。

## 比較と判定

事前登録時点で、同じ取得元で両方の実測がある直近60日の投稿を新しい順に最大6本固定する。24時間値は公開後24時間以上28時間未満、72時間値は72時間以上76時間未満の最初の非欠測値を使う。主に24時間を見て、72時間は補足に使う。日次計画は1本の実測値と過去平均との差を観測として保存し、閾値に対する方向を記録する。従来の2本組は2本の平均で評価する。台帳に観測時刻、比較投稿ID、取得元、差、題材、曜日、投稿時間帯、配信条件、不確実性を保存する。

主指標は両窓がそろう同一取得元の自アカウント実績を優先し、24時間の過去平均と同じ指標の過去最良値との開きを、その指標の判定基準で割って比較する。データが十分でないときは、利用可能な指標を暫定採用し、両窓の候補がなければ冒頭離脱率を使う。初期の改善基準は、冒頭3秒の離脱率が過去平均より3ポイント以上低いこと。リーチ系は過去平均を分母に10%以上の改善を初期値とする。比較対象2本未満、必要な実測なし、またはリーチの過去平均がゼロの場合は保留する。次の仮説には直近の判定と差が渡る。同じ主指標で改善が見えなかった変更は次回の候補から優先的に外す。

## Cloud 間の引き継ぎと既存 Sites

[まる見え杉並区議会](https://suginami-reels-insights.nissy-fortst.chatgpt.site) の Site ID は `appgprj_6b13d132a4cc819194f35cbf3676d74b`。既存 Site の所有者アクセス内に Cloudflare R2 を接続し、SQLite のバックアップと制作データを共有する。対象は `local/publishing/`、`local/reel-analysis/`、`local/editorial/`、`local/collection/`、`local/assets/`。DB とファイルはハッシュを検証して復元する。古い版からの書き込みは拒否されるため、その場合は作業ディレクトリを保全し、新しいチェックアウトで最新の版から再開する。

各 Cloud 実行は既存 Site の `get_site` から当該 Site 専用のサービス認証を実行時に取得する。ツール内のメモリに保持し、端末にはエコーを切った標準入力から1行で渡す。値をユーザー向け出力やコマンド引数に出さない。自分の Cloud 環境に別途秘密として注入する場合の名前は `SUGINAMI_SITES_SERVICE_TOKEN`。

```sh
python video-toolkit/instagram_cloud.py --secret-stdin restore
python video-toolkit/instagram_cloud.py --secret-stdin save
```

初回の確定台帳だけは `save --initialize` で登録する。次の独立した Cloud タスクでは最新版の `main` をチェックアウトし、空の `local/` に復元したうえで `python video-toolkit/instagram_loop.py state` と `baseline --d1-api` を実行する。台帳・参考分析・制作素材と D1 の認証が引き継がれることを確認する。環境設定を更新した場合は Republish した環境を選ぶ。

`save` は台帳と検証グリッドの表示データを同じ版に保存する。元からあるカードも引き続き表示される。保存時に既存 Site の `hypotheses.json` から実験データを読み戻す。定期更新で Site の再デプロイを行う必要はない。公開 GitHub に実際の台帳・作業素材・計測値をコミットしない。

### Sites の運用カレンダー

既存の Sites チェックアウトで、`suginami-calendar.mjs` を同じオリジンから JavaScript として配信する。ダッシュボードの概要と投稿別グラフの間にカレンダーのコンテナを置き、`hypotheses.json` の既存読み込みが成功したときに描画する。

```js
import { mountReelCalendar } from "./suginami-calendar.mjs";

mountReelCalendar(document.getElementById("reel-calendar"), data.hypotheses);
```

カレンダーは月曜始まりの7列で、日本時間の今日を含む30日を表示する。内訳は前14日、今日、後15日。日付のほかは「仮説・動画作成」と「審査・予約」のラベルを表示する。登録済み日程は `hypotheses.json` の実験日と、`planId` がある投稿の計画日から読む。

台帳に実験が入る前に初回の運用日が確定したら、描画の第3引数に `{ anchor: "YYYY-MM-DD" }` を渡す。日次への切り替え日は `dailyFrom` で指定できる。日次計画が登録された後はカードの `cadenceDays: 1` からも日次の運用を読み取り、登録済みの公開枠を飛ばして空き日に制作を見込む。審査は制作が完了したときに始まる。表示は `node --test video-toolkit/tests/suginami_calendar.test.mjs` で確認できる。

## Cloud の制作タスク

毎日09:30（日本時間）の Codex Cloud タスクで制作と評価を行う。完成物を保存した時点で、同じタスクの中から独立審査をサブエージェントに依頼する。

1. 新しい作業領域でリポジトリの `main` を開き、`python -m pip install -r video-toolkit/requirements-collect.txt -r video-toolkit/requirements.txt` で依存関係を用意する。
2. [杉並区議会の一般質問通告](https://www.city.suginami.tokyo.jp/kugikai/kaigi/daihyouippan/index.html) から候補を選ぶ。[本会議の会議録](https://suginami.gijiroku.com/voices/voices/g08v_viewh.asp) で同じ会議日・質問者・議題を探し、区の答弁まで照合する。会議録がまだ出ていない議題は保留し、会議録がある回から異なる未使用の議題を探す。会議録の発言ごとのリンクには `FINO` と `HUID` を含める。以前の計画や公開済みの議題と重複しないことも確認する。
3. 下記形式の候補JSONを共有対象の `local/` の外に置き、`python video-toolkit/instagram_run.py --secret-stdin cycle --daily --minutes-topics 候補JSON` を実行する。共有状態を復元し、本番D1の同期と評価を行う。当日枠が空いていて確認済みの未使用候補が1件あれば、`cycle.planning.status` は `waiting_for_hypothesis` を返す。主指標、前回の観測、参考リール、`context.topics` の質問・答弁の抜粋と `context.content_examples` を読み、その日の題材に適用する変更を一つ提案する。同じコマンドに `--hypothesis 提案JSON` を追加して当日の1本を登録する。当日の制作・審査を再開する場合は同じ計画を使う。公開済み・公開処理中・単発予約済みの枠では新たな動画を追加しない。公式出典が揃わないときは公開済みの会議録から別の未使用議題を探し、候補がなければ評価を続けて理由を記録する。
4. 日付が当日以降で、一般質問通告と会議録の質問・答弁が登録された `work` の `produce` を処理する。新作には学校健診リールと同じ [杉並リールV2](.claude/skills/suginami-reel-v2/SKILL.md) を使う。公式会議録に基づく台本と確定済みのGemini Charon音声を用意し、WindowsのClaude Codeを優先し、利用可能な制作経路で全編のThree.jsシーンを制作する。両方に同じ実験条件と音声設定を適用する。下記のV2引き渡しを使い、審査済みの計画はその版を引き継ぐ。
5. 完成した動画は `review-request.json` とともに `instagram_cloud.py --secret-stdin save` で非公開R2へ保存する。引用確定前なら確認メモと出典の候補を保存する。

### 仮説提案JSON

担当モデルは `planning.date` を `cycle_date` に、`context.metric` を `metric` に記録し、`hypothesis` に変更と期待する効果、`rationale` にこの変更を選んだ理由を書く。参考リールを根拠に使った場合、`reference` に `context.references` の該当項目をそのまま入れる。参考リールの観察は仮説の根拠として扱い、効果の判定は登録時の主指標と既存の24時間・72時間の比較を使う。

```json
{
  "cycle_date": "2026-12-20",
  "metric": "hook_skip_rate",
  "hypothesis": "冒頭字幕を疑問文で始めると、最初の3秒の離脱率が下がる。",
  "rationale": "質問を出すと、その答えが動画にあることを冒頭で伝えられる。",
  "change": {
    "kind": "script",
    "variable": "hook_question",
    "label": "冒頭字幕の文型",
    "from": "概要を示す平叙文",
    "to": "答弁で解決する疑問文",
    "scene": "hook",
    "field": "caption",
    "instruction": "最初の字幕を一つの疑問文にし、答えは会議録の答弁に沿って示す。"
  }
}
```

`change.kind` が `script` の場合、`scene` は冒頭・質問・解説・答弁のいずれかを英語の場面名で指定する。`field` は `title`、`caption`、`narration`、冒頭なら `motif`、それ以外なら `diagram` から一つ指定する。制作担当は登録された `instruction` を各台本とV2の制作指示へ反映する。対象場面と実際の変更を記録し、独立審査で完成動画に反映されているか照合する。

`caption` の場合は `kind`、`variable`、`label`、`from`、`to` を指定する。`variable` は `hook_caption_` または `body_caption_` と `scale`（`"100%"` から90〜125%の整数）、`color`（`"white"` から `"yellow"` または `"cyan"`）、`position`（`"bottom"` から `"top"`）を組み合わせる。同じ設定を両方にレンダーで適用する。いずれの方式も、提案が不正なら `invalid_hypothesis` の理由に沿って修正し、同じ日の既存登録を優先する。

### 出典・台本JSON

候補JSONの `topics` 配列には、該当定例会の一般質問通告URL（`notice_url`）、会議日（`meeting_date`）、質問者（`questioner`）、通告の議題名（`agenda_heading`）、会議録の質問・答弁（`question`、`answer`）を入れる。質問と答弁にはそれぞれ発言の直リンク `url`、発言者 `speaker`、本文から抜いた短い原文 `quote` を記録する。質問者の文字表記は両資料を照合したうえで揃える。

### V2の制作と引き渡し

1. `local/editorial/計画ID/v2/` を非公開の制作フォルダとし、照合済みの候補と同じ形式で `evidence.json` を保存する。議会の映像や原音を使わず、V2スキルに従って表示用・読み上げ用の原稿を別に作る。Geminiの `gemini-3.8-flash-tts`、`Charon`、1.2倍速で音声を確定し、発話時刻を確認する。BGMの権利を確認し、48kHz AACの `mix.m4a` を用意する。
2. V2スキルのブリーフを `opus-brief.md` に書く。ソースは `scene/` に置き、音声と素材は作業フォルダの相対パスで示す。各実行でWindows Claudeの接続を先に確認する。直接の接続が提供されていない場合は、Windows Codexを接続・ファイル作業に使い、モデル実行はWindowsにインストール済みのClaude Codeに委ねる。所有者専用作業フォルダで、最新の制作キットから `python video-toolkit/suginami_opus.py 制作フォルダ` を実行する。実際の応答モデルが `claude-opus-5-5` であることを確認する。WindowsのClaude Codeまたは非公開転送が利用できない回は、原因を記録し、既に確認済みのMacのClaude Codeで同じモデルとV2の制作条件を使う。
3. 現在のCodex Cloudに構成された接続と検証済みホスト鍵で、対象フォルダの入出力だけを非公開で転送する。タスクの本文で渡すのは作業パス、接続先、公開ホスト鍵、照合用ハッシュに限る。Cloudで音声を確定してからWindowsに渡す場合も、シークレットを移す必要はない。実際に応答したモデルの記録 `opus-model-provenance.json` と再描画できるコードを残す。原則としてWindowsのChromiumとFFmpegで実測尺まで描画し、1080×1920・30fpsの無音H.264を `silent.mp4` にする。Windowsでレンダーだけができない場合は、WindowsのClaudeが生成した同じシーンをCloudで描画し、実行先を記録する。
4. 字幕は `captions.ass` に分け、追加書体を使う場合はライセンスの記録とともに `fonts/` に置く。制作フォルダに `narration-display.txt`、`narration-reading.txt`、`post-caption.txt`（本文案）、下記の `package.json` を用意する。Cloudで `python video-toolkit/instagram_run.py finish-v2 計画ID --producer 制作実行ID` を実行し、字幕を合成して投稿用サイズに収める。完成動画の全編デコードと字幕の全フレーム検査を通した版から、ハッシュ付き審査依頼を発行する。最終再生とUIの重なりはV2スキルに沿って確認する。どの実行先でもOpusの実応答、映像、Charon音声が揃わないときは、揃った資料と失敗した工程を非公開R2へ保存し、同じ条件で再開する。

```json
{
  "title": "動画の見出し",
  "narration_voice": {"model": "gemini-3.8-flash-tts", "voice": "Charon", "tempo": 1.2},
  "change": {"variable": "hook_caption_color", "from": "white", "to": "yellow"},
  "treatment_evidence": [{"start_s": 0.2, "end_s": 2.5, "description": "冒頭の問いの字幕を黄色で表示"}],
  "content_profile": {
    "audience": "杉並区立学校の児童生徒と保護者",
    "opening_line": "学校で困ったとき、どこに相談する？",
    "answer_at_s": 7.5,
    "takeaway": "相談先を記したカードの確認方法が分かる"
  },
  "credits": "BGM・書体・素材の権利表記"
}
```

`change` には `production.json` の `change` をそのまま入れる。投稿文案は視聴者が知りたい要点を見出しと1〜2文にまとめる。公開用の本文には会議録名・会議日・質問者を追加する。素材の利用条件上、公開文での表示が必要な場合は `public_credits` にその表記を入れる。実際に使った制作モデル・音声設定・自主制作曲の情報は非公開の制作記録へ残し、AI情報ラベルは公開時にMetaで指定する。一般質問通告と質問・答弁の直リンクは非公開の出典記録と審査に使用する。`content_profile` は実際に完成した映像と音声を基に書く。`opening_line` は視聴者に示した実際の冒頭の一言、`answer_at_s` は冒頭の問いへの具体的な答えが画面またはナレーションで初めて伝わる再生時刻（秒）。審査では `treatment_evidence` とこの4項目を完成動画と照合する。

### Claude費用の記録

制作キットを個別転送する場合は `suginami_opus.py` と同じ場所に `suginami_usage.py` も置く。Cloudの実行IDはCLI起動単位。結果の累積額を優先し、欠けている場合は取得できたモデル別料金の小計のみを扱う。請求確定額や個別HTTPリクエスト数は推定しない。失敗時は同じ計画の `v2/failed-usage/` に実行ID別の記録を保全し、既存の切替通知だけを更新する。更新結果が pending の場合に新規通知や再生成を行わない。完成分と失敗分は別表示し、複数の表示を足して集計しない。

### Macで受理されたジョブの追跡

MacのジョブIDを受け取った担当はすぐに、当該計画の v2/mac-opus-attempt.json に job_id、requested_model、送信入力の input_sha256、status（result_unknown）、output_received（false）、last_confirmed_status を記録して既存の非公開保存で版を確認する。保存競合時もIDを保全し、再投入しない。接続断、429、照会不能は実行失敗を意味しない。

既存の担当内で `python video-toolkit/instagram_mac_status.py --secret-stdin 計画ID --job-id 受理済みID` に既存認証を非表示の標準入力で渡す。読み取り専用で、終了値2は未完。lookup_only は保存記録の照合だけを示す。元の入力ハッシュも照合し、一致時のみ Mac の mac_job でそのIDだけを読む。429時は Retry-After を守り、指定がなければ5分、15分、30分と間隔を空ける。追加照会は最大3回、解消しなければ保留。unverified、記録不一致、成果未受領では完了・再生成を認めない。新規の定期実行や通知を追加しない。

同じ計画のMac試行記録が残る間、`claim-astra` は `inspect_only` で停止する。記録を消して進めない。成果取得後も実モデル、入力と成果のハッシュ、独立審査、preflight の確認を維持する。

### Windows・Macで制作できない日のCodex Astra実行

先にWindows、次にMacの既存Claude Codeを確認する。両方とも接続・起動・非公開転送の段階で利用できず、同じ計画に稼働中・成否不明のジョブや使用可能なシーンがない場合は、Codex Cloudの GPT-6.3 Astra（`gpt-6.3-astra`）を使う。Windows・Macは既存のClaude Codeセッションで起動し、動画生成にAnthropicの直接APIキーを使わない。接続先で描画だけができなければ、受け取ったシーンをCloudで描画する。ポリシー拒否や成否不明のジョブが残る場合は進捗を保全する。

1. Chromium、FFmpeg、Playwright、固定版Three.js（`three@0.160.1`）を専用作業領域に用意する。Chromiumが長い一時パスで起動しない環境では、所有者限定の短い一時パスを使う。通告・会議録の出典、`opus-brief.md`、表示用と読み上げ用原稿、確定済み `mix.m4a`、実測時刻とフレーム数を書いた `speech-timing.json` を当日計画のV2フォルダに揃える。制作ブリーフのファイル名は両経路で共通。
2. 非公開Sites認証を標準入力で渡して、両端末の失敗理由を指定し、共有上の制作枠を確保する。

```sh
python video-toolkit/instagram_run.py --secret-stdin claim-astra 計画ID \
  --windows connection_error --mac unavailable
```

3. 終了0、`status=claimed` と保存版を確認した実行だけが制作を開始する。計画単位の既存Discord切替通知の状態を記録する。返された `agent_task` の末尾を `spawn_agent` の `task_name` に使い、`model: "gpt-6.3-astra"`、`fork_turns: "none"` を明示する。計画フォルダの場所と制作指示だけを渡す。担当は入力を読んで `scene/index.html` と必要なシーンファイルをそのフォルダに書く。Three.jsは `./three.module.js` を読み込む。認証・台帳・通知・投稿を扱わせない。起動や成否が確認できない場合は、同じ担当を照合して記録を保全する。
4. 親がツール応答で返った担当名、明示したモデル指定と当該担当の制作完了を照合する。終了を自称するJSONだけで進めない。完了が確認できたとき、返された同一の完全な担当名を指定してモデル記録を保存し、無音映像を描画する。

```sh
python video-toolkit/instagram_run.py --secret-stdin render-astra 計画ID \
  --agent-task /root/astra_scene_確保時の実行ID \
  --three /専用領域/node_modules/three/build/three.module.js
```

5. `rendered` で通常の `finish-v2`、独立審査、preflight、引き渡しへ進む。出典、確定音声、Three.jsの制作条件、公開枠の条件は同じ。既存のDiscord完成通知にCodex Astraの制作経路とClaude直接API未使用を記録する。描画だけが失敗した場合は、同じ担当の保存済みシーンで描画を再開する。

Cloudの有料Claude生成は終了した。既存 `cloud-opus` コマンドは記録済みOpusシーンの描画再開に限る。過去のモデル・費用・失敗記録と、審査済みの既存予約は照合に引き続き使う。

### 審査済みの投稿予約をV2で更新する

既存の未公開リールをV2で作り直す依頼では、確認用の指示がある場合を除き、独立審査に通った最新版を同じ計画ID・公開日・18:00枠に反映する。現在の予約を残した状態で、最新の非公開共有状態を復元し、`python video-toolkit/instagram_run.py finish-v2 計画ID --producer 制作実行ID --replace-ready` で差し替え候補を作る。候補を非公開R2へ保存し、元の予約とは別に完成MP4・投稿文・公式出典を独立審査する。審査票は既存項目と、公開文と公式出典の照合結果 `checks.caption_sources`、審査した公開文の `caption_sha256` を含める。

審査合格後は最新の共有台帳と当日の公開実行記録を再確認し、`python video-toolkit/instagram_run.py review 計画ID 審査票 --replace-ready 候補の計画SHA-256` を実行する。`instagram_cloud.py --secret-stdin save` で保存し、同じ計画日と差し替え版のSHA-256が公開引き渡しに載ったことを読み戻す。元版の承認記録は非公開の候補フォルダに保管する。日付指定の個別予約がある場合は、その独立審査済みリリースと既存公開タスクの該当分岐を対応させて更新する。公開開始後または公開済みの場合は既存の公開記録を照合し、所有者が指定した差し替え処理だけを扱う。

### 従来の会議録レンダーを手動で再現する場合

台本JSONは `title`、採用した候補と同じ `evidence`、`scenes` を持つ。場面は `hook`、`question`、1つ以上の `explanation`、`answer` の順。各場面の `kind`、`title`、`audio`（読み上げ文）、`caption`（短い字幕）を記録し、冒頭以外には `diagram` を1〜3項目入れる。図解項目は短い `label` と `icon`（`road`、`person`、`tray`、`building`、`coin`、`document`）を指定する。冒頭には任意で同じ値の `motif` を指定できる。議員の問題提起、区の説明、未決定の事項は明確に区別する。完成時に通告と会議録のURLが投稿文案へ入る。

既存の Gemini ナレーションを使えない場合は、Cloud 内で `python -m pip install --only-binary=:all: pyopenjtalk-plus==0.4.1.post10` を実行し、実験の最初の動画から `render-minutes ... --voice-engine openjtalk` を両方に指定できる。ナレーションエンジンの利用可否は制作前に確認する。音声設定は実験IDごとに固定し、使用した音声のクレジットを投稿文に含める。

## 独立審査と公開

1. 制作担当は `review-request.json` と完成ファイルを非公開R2に保存する。前回から残っている審査待ちのうち、投稿計画日が当日以降で一般質問通告と公式会議録の出典がそろった完成品も対象にする。
2. 制作の会話履歴を継承しないサブエージェントに、一般質問通告と会議録の質問・答弁の直リンク、審査依頼、完成MP4のパスを渡す。審査担当は資料を自分で開き、通告との議題・質問者・会議日の一致、会議録との質問・答弁の意味や条件の一致、制作条件、再生、音声・字幕、出典と権利を確認する。
3. 審査結果は `reviewer`、`plan_sha256`、`video_sha256`、`checks.official_facts`、`checks.treatment`、`checks.playback`、`notes` に加え、`checks.question_notice` と `checks.official_minutes` を真偽値で記録する。審査依頼に `content_profile` がある場合は4項目を完成動画と照合し、`checks.content_profile` を真偽値で記録する。制作担当は `python video-toolkit/instagram_run.py review 計画ID local/…/review.json` で版を照合して記録する。両資料を含む確認がすべて通った版に `publication-handoff.json` が発行される。 `instagram_cloud.py --secret-stdin save` で非公開R2に引き渡す。

審査担当は修正が必要な項目を `false` とし、根拠と修正箇所を `notes` に記録する。制作担当がその箇所を直し、再合成したMP4の新しいハッシュに対して独立審査をやり直す。合格の `notes` に記録した補足は公開を止める条件にならず、自動で字幕や音声に反映されることもない。

### 完成ミックスのローカル試聴（Linux Cloud、Python 3.11以上）

制作担当の仕上げ確認と独立審査の双方で、各自が同じ版の完成MP4を音付きで全編確認する。長い音声が省略される環境では、審査依頼があるフォルダの `final.mp4` から次の方法で聞き直せる。公開・共有・送信用のファイルは作らない。

```sh
umask 077
PRIVATE_DIR=$(mktemp -d)
python video-toolkit/review_audio_local.py "$REQUEST" "$PRIVATE_DIR/listen"
```

`REQUEST` は当該版の `review-request.json` の絶対パス。試聴用ディレクトリはGitと同期対象外の非公開領域に置く。ハッシュ確認後、FFmpegで音声を等速の16 kHzモノラルWAVに取り出す。`clips.json` の intervals は開始・終了秒。5秒刻みで最大5.5秒ずつ、隣の区間と0.5秒重ねる。最後の短い区間も聴く。

音声入力対応の functions.exec では、当該環境内で各WAVを順に次の形式で直接聴く。パスは手元で作った専用フォルダの絶対パスに置き換える。認証情報や素材本文、Base64文字列をテキスト出力しない。外部サービスに送らない。

```js
const clip = "/tmp/専用フォルダ/listen/000.wav"
const result = await tools.exec_command({cmd: "base64 -w0 " + clip, max_output_tokens: 300000})
if (result.exit_code !== 0 || !result.output.startsWith("UklG")) throw Error("audio_unverified")
audio("data:audio/wav;base64," + result.output)
```

終了値0と `listen_required` は抽出完了のみ。音声が省略された、実音を直接認識できない、区間が欠けた、版が違う、映像と音声を通して照合できない場合は、未確認区間を記録し審査を保留する。ASR、音量、波形、再生コマンドの成功では代用しない。冒頭・中盤・終盤の伴奏と声、主語や助詞、固有名・数値の発音を表示原稿と突き合わせる。音声用にかな書きする場合は助詞を実際の読みで指定し、表示原稿の表記を維持する。指摘箇所は時刻を添え、変更後は新ハッシュで独立再審査する。検査後に試聴用の一時コピーだけを破棄する。


### 当日枠の読み取り専用検査

独立審査後の保存完了時と、18時の公開ジョブ確保前に、最新 main の専用チェックアウトで次を実行する。非公開 Sites のサービス認証はエコーを切った標準入力の1行で渡す。対象日は実行時の日本時間に固定する。

```sh
python video-toolkit/instagram_preflight.py --secret-stdin --plan-id "$PLAN_ID"
python video-toolkit/instagram_preflight.py --secret-stdin --plan-id "$PLAN_ID" --fingerprint "$FINGERPRINT"
```

1行目の計画ID・版・fingerprint・main SHAを同じ枠の非公開記録に残し、2行目に保存時の値を使う。fingerprint は計画・MP4・引渡し・投稿文のハッシュをまとめた照合値。初回は保存結果の版と各ハッシュを照合する。検査中に main が進んだ場合は最新版で読み直す。

終了0かつ `reviewed` は素材照合の通過のみ。公開済みの証明や実行許可には使わない。18時まで待機し、既存のPublishing・Meta照合と公開制限を維持する。その他の終了・読取失敗・予定計画や比較値が不明の場合は新規ジョブを取得しない。`quality_criteria_updated` は差分キーを記録し、`inspect_only` または attempt・receipt が真なら既存結果の照合に限定する。検査から送信、再制作、再審査、保存を開始しない。

18:00（日本時間）のタスクで `python video-toolkit/instagram_publish.py --v2-only --from-date YYYY-MM-DD` を実行する。Sites のサービス認証は標準入力の1行で、Meta のアクセスは `INSTAGRAM_PUBLISH_ACCESS_TOKEN` で渡す。`--from-date` を省略すると Meta の接続と投稿権限の照会になる。投稿用の MP4 は審査前に5,800,000バイト以内に書き出す。公開タスクは、当日の審査済み動画と投稿文を照合して最大1本を AI 情報ラベル付きで公開し、Meta で確認した投稿 ID を非公開 R2 に記録する。投稿の実行記録があるときは公開一覧を照合し、同日の再送を止める。

審査後に品質基準が変わると、公開CLIは `reconciliation_checked` と計画IDを返し、`blocked` に `quality_criteria_updated` と差分キーを格納する。Publishing v2 アダプターは `blocked` を転送しないため、`reconciliation_checked` に計画IDが付いた場合はその計画の審査基準差分を確認する。未投稿かどうかは必ず公開記録・公式一覧で照合する。計画なしと区別して同じ枠に保留理由を記録し、再送しない。共有台帳と同じ計画の `replace_ready` 手順と権限を確認する。審査時の旧版へ戻して公開しない。

公開の確定後、同じ実行で検証済みの最新mainのチェックアウトから `python -I video-toolkit/instagram_followup.py --plan-id 計画ID` を呼ぶ。Sitesのサービス認証はエコーを切った標準入力の1行で渡す。リポジトリ直下の旧CLIと同名のモジュールがあるため、作業フォルダのコピーや `python -c` による起動を避ける。R2に固定した旧版（SHA-256 `5991d8636d8e410c9613248b4567100ca1f8363c4c79b1706dad8924f15c5fc9`）はmainと異なる。固定版が指定された定期実行は、担当が参照先を変更するまで固定版の検証条件を維持する。

公開リンクが先に送達された場合も、当日または翌日にD1で確定した投稿を既存の同期・保存で照合する。リンクと動画の受領ID・公開記録が一致し、既存の添付付き通知が未編集で元の案と一致したときに限り、その通知の本文を一度だけ更新する。既に公開後の本文と一致するときは受領記録のみを保存する。結果不明の更新を再試行せず、別メッセージを送らない。

この処理は非公開 R2 の公開記録と本番 D1 の投稿 ID・公開日が一致してから、台帳、ダッシュボード、Discord を更新する。D1 への到着を待つ結果は、次回09:30の同期・評価で照合し、確認できた最新の実測を反映する。

既存の別経路で公開したリールを照合するときは、確定したメディア ID または公開 URL を記録できる。

```sh
python video-toolkit/instagram_cloud.py --secret-stdin publication 計画ID --media-id InstagramメディアID
python video-toolkit/instagram_cloud.py --secret-stdin publication 計画ID --permalink https://www.instagram.com/reel/SHORTCODE/
```

次回の制作タスクでこの結果を取り込み、D1 で確認した投稿に紐づける。手動で同期して公開時刻を確認する場合は `bind` と `evaluate` も利用できる。

## Discord の動画完成通知

Discord の「Nissy(携帯)のサーバー → その他 → システム」の既存スレッドに、公開予定日が日本時間の当日以降で、V2の制作記録とMP4のSHA-256を確認できた完成版を、非公開R2への保存後に通知する。独立審査前の通知にはその状態を表示する。公開がMeta公式APIで確定したら、同じスレッドへInstagramのリールURLを別メッセージで送る。D1の計測は従来の同期で取り込む。公開リンクの通知はD1の計測到着とは別に処理する。

日付指定の単発投稿を制作した場合は、完成MP4と投稿文を非公開R2へ保存し、`publishing/standalone-publications/リリースキー/creation.json` に `key`、`jst_date`、`jst_time`、`title`、`video_chunks`、`video_sha256`、`caption_sha256` を記録する。`python video-toolkit/instagram_cloud.py --secret-stdin discord --standalone-created リリースキー` で完成動画を通知する。既に予約済みの単発動画は審査済みリリースから通知できる。単発公開の既存スクリプトが `published` または `already_published` を返したら、同じ実行で `python video-toolkit/instagram_cloud.py --secret-stdin discord --standalone-published リリースキー` を呼ぶ。ハッシュを確認した公開記録からリンクを読み、同じ公開リンクは一度だけ通知する。公開後にリンク通知が確定しなかった単発枠は、次回の保存でも既存の公開記録と通知記録を照合する。

フォーラムの専用Webhookは [Discord通知設定](https://suginami-reels-insights.nissy-fortst.chatgpt.site/internal/discord) で管理する。秘密は暗号化して非公開R2に保存する。`python video-toolkit/instagram_cloud.py --secret-stdin discord --verify-only` では送信先を照会する。

定期タスクが共有状態を保存してから、Codex Cloudが指定の既存スレッドに返信する。保存した完成ファイルのSHA-256を照合し、そのMP4をメッセージに添付する。20 MiBを超える場合はDiscord視聴用のH.264版を作り、元のMP4は非公開R2に保持する。アップロードがHTTP 413で拒否された場合は、9.5 MB以下の視聴用コピーで一度だけ再試行する。MP4を確認できない場合は `video_pending` として扱い、次回の保存で未送信分を確認する。

CloudとSites間では一時鍵でWebhookを暗号化して受け渡し、Cloudがメモリで開く。送信済みの計画IDは再送を防ぐ。Discordの応答が不明な場合は `delivery_uncertain` とし、投稿された可能性があるため自動再送を止める。

## 定期実行の確認

| Codex Cloud の起動時刻（日本時間） | 処理 |
| --- | --- |
| 毎日 09:30 | D1の同期と評価を行い、当日枠が空いていれば仮説・構成を決めてV2を1本制作する。完成版は別担当が審査する |
| 毎日 18:00 | 当日の審査済みリールを Meta 公式 API で公開する。公開が確認できた分の D1 照合、ダッシュボード更新、Discord 通知を同じ実行で始める |

Cloudflare Worker が取得した本番 D1 の実測を、Instagram の確定公開日時を起点とする24時間・72時間の計測窓に当てはめる。窓内に実測がなければ欠測として記録する。Cloud 側の作業結果には、台帳の版、制作・審査待ち、公開結果、D1 待ち、ダッシュボードへの反映状況を記録する。

本番の定期登録前に、別の Cloud 実行で共有状態の復元、本番 D1 の読み取りと Sites の読み書きを確認する。テストだけを実行する場合は `video-toolkit` 内で `python -m unittest discover -s tests -v` を使う。テストの台帳と計測値は一時領域に作成する。

## 所有者の品質指摘と独立審査

品質の指摘は次の題材にも通じる判定方法に一般化し、[V2の重要事項](.claude/skills/suginami-reel-v2/references/quality-criteria.json)に保存する。日次の仮説には `context.quality_criteria`、制作には `production.json` の同じ項目を使う。Windows・Mac・Cloudのいずれでもその内容をOpusのブリーフに含める。

2026年12月26日以降の通常枠では、審査済みでも重要事項が古いV2は公開対象から外す。当日作業が `replace_ready` なら既存の同一計画の差し替え手順で更新し、保存済みの候補があればその審査から再開する。

通常制作・予約差し替えの審査依頼には、制作時点の基準と結果形式が付く。審査担当は完成MP4を音付きで通して確認し、各基準について `checks` に真偽、`quality_evidence` の同名キーに `{"at_s":[再生秒数],"observation":"実際に見聞きしたこと"}` を記録する。冒頭は、初見で想像できる生活場面と、同じ問いへの答えが最初に出る時刻を `plain_opening` に記録する。カット構成の合格には異なる切替時刻を2か所以上添える。未確認は審査待ち。不具合は該当項目を false にし、その位置と直すべき状態を記す。修正して新しいMP4を再保存し、その版が独立審査を通ってから公開枠へ渡す。
