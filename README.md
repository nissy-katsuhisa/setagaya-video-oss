# 丸見え世田谷区議会

世田谷区議会の公開資料から、Claude Codeで縦型解説動画を作るプロジェクトです。

- [video-toolkit/](video-toolkit/README.md) は収集、構成、ナレーション、書き出しを担当します。
- [dashboard/](dashboard/README.md) は制作済みの動画と資料を閲覧するローカル画面です。

## ダッシュボードなしで既存プロジェクトに追加

導入先のプロジェクトでClaude Codeを開き、次のように依頼できます。

> https://github.com/nissy-katsuhisa/setagaya-video-oss.git の制作機能をダッシュボードなしで追加してください。このREADMEと video-toolkit/CLAUDE.md の手順に沿って既存の設定を保ち、サンプルから縦型MP4を書き出して確認してください。

Claude Codeは `video-toolkit/` だけを取り込み、次の手順で導入します。GitHubリポジトリへのアクセス権を持つ環境で実行します。

1. 導入先に `video-toolkit/` を置きます。既存の同名ファイルがある場合は内容を確認して統合します。
2. `video-toolkit/.claude/skills/` の `council-video-storyboard` と `council-video-design` を導入先の `.claude/skills/` に追加します。各スキルの参照資料も一緒にコピーします。
3. 導入先の `CLAUDE.md` に「議会動画を作るときは `video-toolkit/CLAUDE.md` を読んで制作・検証する」と追記します。未作成の場合はこの指示を書いたファイルを作ります。導入先の `.gitignore` に `/local/`、`.env`、`.env.*` を追加し、`.env.example` はコミット対象にできます。
4. Python 3.10以上とFFmpeg 5.1以上（ffprobe、libx264込み）を用意し、導入先のルートで次を実行します。サンプルには音声と日本語フォントを同梱しています。

```sh
python -m pip install -r video-toolkit/requirements.txt
python video-toolkit/make_video.py video-toolkit/examples/video-plan.json local/demo.mp4
ffprobe -v error -show_entries stream=codec_name,codec_type,width,height,r_frame_rate:format=duration local/demo.mp4
```

出力は俯瞰アニメーション、図解、字幕、ナレーション、架空の議会原音が入った縦型動画です。

### sparse-checkout で制作機能だけ取得

次は導入先のプロジェクトルートで実行する例です。作業先に同名フォルダがあるときは内容を確認してから取り込んでください。

```sh
git clone --filter=blob:none --sparse https://github.com/nissy-katsuhisa/setagaya-video-oss.git /tmp/setagaya-toolkit-source
git -C /tmp/setagaya-toolkit-source sparse-checkout set video-toolkit
cp -R /tmp/setagaya-toolkit-source/video-toolkit .
```

取得後、上の手順2〜4を行います。ナレーションをGeminiで新規生成する場合は、[設定例と制作コマンド](video-toolkit/README.md) を参照してください。

## ダッシュボードを使う

リポジトリ全体をクローンした場合は `python dashboard/build.py` と `python dashboard/serve.py` で同梱サンプルを閲覧できます。既存のカタログの利用方法は [ダッシュボードの手順](dashboard/README.md) にあります。

コードとドキュメントのライセンスは [MIT](LICENSE) です。地図、録画、フォント、合成音声の出典は [制作機能の出典とライセンス](video-toolkit/THIRD_PARTY_NOTICES.md) を参照してください。
