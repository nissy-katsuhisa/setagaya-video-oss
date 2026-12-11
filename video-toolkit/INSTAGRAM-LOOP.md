# 杉並区議会リールの改善ループ

対象は Instagram の `@marumie_suginamikugikai`。計測は既存の Cloudflare Worker `setagaya-social-ledger` と15分間隔の Cron に任せる。Codex Cloud は本番 D1 を読み、`local/publishing/social.sqlite3` に同期する。Instagram での公開・編集・予約は既存の投稿フローで行う。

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

毎日 JST に `cycle` を実行すると、同期と過去分の評価を先に行う。JST の起点から2日おきに仮説を1つ立て、当日と翌日用の計画を1本ずつ登録する。初回の実行日が既定の起点。開始日を指定する場合は `--anchor YYYY-MM-DD` を使う。既存の台帳は直近の実験日から数え、登録済みの2本の日程を引き継ぐ。同じ日の再実行は登録済みの実験を返す。

```sh
python video-toolkit/instagram_loop.py cycle --d1-api
python video-toolkit/instagram_loop.py instructions 実験ID
```

事前に `local/publishing/suginami-topics.json` に、[杉並区議会の会議録](https://suginami.gijiroku.com/voices/voices/g08v_search.asp) と [公式録画](https://suginami.gijiroku.com/voices/g07_Video_Search.asp) で照合した候補を用意する。次回分も含めて、未使用の異なる議題が2件以上必要。候補順に採用する。各 `topic_id` には `editorial.py prepare --ward suginami` が生成した質問 ID を使う。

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

サイズ変更を指定する場合は `hook_caption_scale` または `body_caption_scale` と `"value":"110%"` を使う。開始秒に加えて終了秒を記録する場合は `end_s` を入れる。冒頭のサイズ・色は冒頭の焼き付け字幕に、本文のサイズは冒頭以降の焼き付け字幕に適用される。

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

事前登録時点で、同じ取得元で両方の実測がある直近60日の投稿を新しい順に最大6本固定する。各 KPI の24時間値は公開後24時間以上28時間未満、72時間値は72時間以上76時間未満の最初の非欠測値を使う。判定は24時間、72時間は補足。実験の2本とも同じ取得元の実測が必要。台帳は観測時刻、比較投稿 ID、取得元、差、題材、曜日、公開時間帯、確認できた配信条件、判定と不確実性を保存する。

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

台帳に実験が入る前に初回の運用日が確定したら、描画の第3引数に `{ anchor: "YYYY-MM-DD" }` を渡す。登録後は直近の実験日を基準に2日おきの制作日程を見込む。「審査・予約」は毎日15:30の審査と、承認済み動画の既存投稿フローへの引き渡しを表す。表示する日付とラベルは `node --test video-toolkit/tests/suginami_calendar.test.mjs` で確認できる。

## Cloud の制作タスク

制作と審査用に別々の Codex Cloud 実行を使う。同じ台帳を共有するため、制作と審査の実行時刻には余裕を持たせる。

1. 新しい作業領域でリポジトリの `main` を開き、`python -m pip install -r video-toolkit/requirements-collect.txt -r video-toolkit/requirements.txt` で既存制作キットの依存関係を用意する。
2. `python video-toolkit/instagram_run.py --secret-stdin cycle --anchor YYYY-MM-DD` を実行する。共有状態の復元、公開結果の受け取り、杉並区議会の公式録画一覧からの議題候補補充、D1 同期、評価、2日おきの仮説登録と2本分の制作指示の発行、Sites への書き戻しまでを実行する。初回の `--anchor` を以降も保持する。比較対象が2本未満でも制作指示を出す。仮説を登録した実行で、そのまま2本の素材確認と制作に進む。
3. `work` の `produce` だけを制作する。`python video-toolkit/instagram_run.py gather 計画ID` で、その議題の公式録画を保存する。公式会議録や録画から、同じ論点について質問・答弁それぞれの発言者、正確な開始・終了秒、引用箇所を確認し、既存の照合形式に各発言の `quote` を加えた `evidence.json` を作る。引用や時刻を確認できない場合は根拠が揃うまで制作を待つ。
4. `python video-toolkit/instagram_run.py prepare 計画ID local/…/evidence.json` が出力する構成指示とスキーマから、同じフォルダーに `result.json` を作る。画面の字幕は短くし、公式の決定と検討中の説明を区別する。`python video-toolkit/instagram_run.py render 計画ID --producer 制作実行ID` で既存の日本語TTSとレンダラーを使い、当該実験の変更を映像に適用する。共通の冒頭素材を `local/assets/suginami-opening.mp4` で再利用する。
5. 完成した候補に対して `review-request.json` が作られたら、制作実行で `instagram_cloud.py --secret-stdin save` を実行する。失敗した議題についても照合途中の資料を同じ方法で保存し、次回に再開できるようにする。

既存の Gemini ナレーションを使えない場合は、Cloud 内で `python -m pip install --only-binary=:all: pyopenjtalk-plus==0.4.1.post10` を実行し、実験の最初の動画から `render ... --voice-engine openjtalk` を両方に指定できる。音声設定は実験IDごとに固定する。Open JTalk の音声クレジットは MP4 と投稿引き継ぎJSONに入るので、既存投稿フローで投稿文にも反映する。

## 独立審査と既存の投稿フロー

1. 独立した Cloud タスクで `instagram_cloud.py --secret-stdin restore` と `instagram_run.py orders` を実行する。`independent_review` の計画を対象に、制作時の回答から独立して公式資料と録画を確認し、完成MP4の映像・音声・字幕と照合する。レビューはファイルの版に紐づけ、肯定が確認できない検査を通過扱いにしない。
2. 事実・変更・再生の検査結果を既存のレビュー形式に記入し、`python video-toolkit/instagram_run.py review 計画ID local/…/review.json` を実行する。承認済みの計画には素材のハッシュを添えた `publication-handoff.json` が発行される。レビュー後に `instagram_cloud.py --secret-stdin save` で共有状態とダッシュボードを更新する。
3. 既存の投稿フローは承認済みの `publication-handoff.json` と完成ファイルを使う。Instagram が公開完了を返した時点で、投稿フロー側が元の `plan_id` と公開結果を次のどちらかの形式で記録する。同じ公開情報の再送は同じ結果を返し、異なる情報による上書きは拒否される。予定や公開失敗は受け渡しの対象外。

定期投稿は18:00 JST以降に `python video-toolkit/instagram_publish.py --from-date YYYY-MM-DD` を実行する。Sitesのサービス認証は標準入力の1行で、Metaのアクセスは `INSTAGRAM_PUBLISH_ACCESS_TOKEN` で渡す。`--from-date` を省略するとMetaの接続と投稿権限の照会だけを行う。投稿用のMP4は審査前に5,800,000バイト以内に書き出し、公開タスクは審査済みの版とSHA-256を照合する。投稿の実行記録があれば公開一覧を照合し、同日の再送を止める。

```sh
python video-toolkit/instagram_cloud.py --secret-stdin publication 計画ID --media-id InstagramメディアID
python video-toolkit/instagram_cloud.py --secret-stdin publication 計画ID --permalink https://www.instagram.com/reel/SHORTCODE/
```

次回の制作タスクでこの結果を取り込み、D1 で確認した投稿に紐づける。D1 に未収録の公開結果は後日再照合する。手動で同期して公開時刻を確認する場合は従来の `bind` と `evaluate` も利用できる。

## Discord の動画完成通知

Discord の「Nissy(携帯)のサーバー → その他 → システム」に、独立審査済みの動画を保存したときだけ通知する。動画付きの通知には投稿文章・仮説・投稿日時を表示する。公開前は審査済みプランから作った投稿文案と予定日を表示し、時刻の確定前は未確定と表示する。投稿する側は `publication-handoff.json` の `caption` を参照する。公開後はD1で確認した実際の投稿文と公開日時（JST）を表示し、Instagramの投稿IDだけを同じスレッドに別メッセージで一度送る。フォーラム本体の「チャンネル編集 → 連携サービス → ウェブフック」で専用Webhookを用意し、コピーしたURLを所有者向けの [Discord通知設定](https://suginami-reels-insights.nissy-fortst.chatgpt.site/internal/discord) に貼る。秘密は暗号化して非公開R2に保存する。Codex Cloudから `python video-toolkit/instagram_cloud.py --secret-stdin discord --verify-only` を実行すると、Discordを照会して「その他」フォーラムのWebhookと確認する。設定と接続確認ではDiscordへの投稿は発生しない。

定期タスクが共有状態を保存してから、Codex Cloudが指定の既存スレッドに返信する。審査済みファイルのSHA-256を照合し、そのMP4をメッセージに添付する。20 MiBを超える場合はDiscord視聴用のH.264版を作り、元のMP4は非公開R2に保持する。アップロードがHTTP 413で拒否された場合は、9.5 MB以下の視聴用コピーで一度だけ再試行する。MP4を確認できない場合は `video_pending` として扱い、次回の保存で未送信分を確認する。

CloudとSites間では一時鍵でWebhookを暗号化して受け渡し、Cloudがメモリで開く。送信済みの計画IDは再送を防ぐ。Discordの応答が不明な場合は `delivery_uncertain` とし、投稿された可能性があるため自動再送を止める。

## 定期実行の確認

| 日本時間 | 処理 |
| --- | --- |
| 毎日 09:30 | Codex Cloud でD1を同期して過去分を評価する。2日おきに仮説を登録し、同じ実行で2本の制作に進む |
| 毎日 15:30 | 別の Codex Cloud 実行で、完成した候補を独立審査する |
| 計画日の 18:00 | 既存の承認・投稿フローでの公開枠 |
| 毎日 19:00 | 固定時刻への切り替え後、Cloudflare Worker で対象リールを計測する |

18:00に公開したリールは、翌日と3日後の19:00が公開後25時間と73時間で、どちらも既存の計測窓に入る。Cloudflare Cron の19:00 JSTは `0 10 * * *`（UTC）。公開がずれた場合もInstagramの確定公開日時を基準にする。19:00の取得が計測窓から外れる場合や、取得に失敗した場合は、計測窓が開いている間に既存の取得経路で補う。窓内に実測がなければ欠測として記録する。

Cloudflare側を切り替える前に、既存 Worker の15分 Cron が他のアカウントや処理に使われているか、直近の公開リールに計測待ちがあるかを確認する。共用 Cron は維持し、対象リールの計測だけに固定時刻を適用する。設定変更後は本番D1の観測時刻を確認する。Cloud側の作業結果には台帳の版、評価件数、制作・審査待ち、公開待ち、ダッシュボードへの反映状況を記録する。

本番の定期登録前に、別の Cloud 実行で共有状態の復元、本番 D1 の読み取りと Sites の読み書きを確認する。テストだけを実行する場合は `video-toolkit` 内で `python -m unittest discover -s tests -v` を使う。テストの台帳と計測値は一時領域に作成する。
