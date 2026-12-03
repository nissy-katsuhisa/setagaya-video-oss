# 外部資料とソフトウェア

## 世田谷区議会の公開資料

- 会議日程、質問項目、審議結果、質問・答弁要旨、速報会議録の取得元。[世田谷区議会公式サイト](https://www.city.setagaya.lg.jp/gikai/index.html)
- 正式会議録と発言アンカーの取得元。[世田谷区議会 会議録検索](https://kugi.city.setagaya.tokyo.jp/voices/)
- 議員別と速報の録画の取得元。[インターネット議会中継](https://setagaya-city.stream.jfit.co.jp/)・[速報版](https://bn-setagaya-city.stream.jfit.co.jp/)

公式資料の原本、抽出テキスト、録画は実行時に手元へ保存します。同梱のデモ動画は架空の質疑です。収集した資料の再配布や議会映像を用いた動画の公開前に、出典ページの利用条件と必要な許諾を確認してください。[世田谷区公式サイト「著作権・リンク」](https://www.city.setagaya.lg.jp/02002/7723.html)・[議会中継の利用案内](https://setagaya-city.stream.jfit.co.jp/)

## 実行時に使うソフトウェア

| 用途 | ソフトウェアとライセンス |
| --- | --- |
| HTMLとPDFの取得・読み込み | [Requests](https://github.com/psf/requests/blob/main/LICENSE)（Apache-2.0）、[Beautiful Soup](https://pypi.org/project/beautifulsoup4/)（MIT）、[pypdf](https://github.com/py-pdf/pypdf/blob/main/LICENSE)（BSD-3-Clause） |
| 動画の確認・書き出し | [FFmpegとffprobe](https://ffmpeg.org/legal.html)。使用するビルドに応じて適用条件が異なります。書き出しには libx264 が必要です。 |
| サンプル映像の作り直し | [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE) と手元の日本語フォント。フォント本体の利用条件は配布元で確認してください。 |
| AI構成案 | [Claude Code](https://code.claude.com/docs/)。利用条件は提供元に従います。 |
| ナレーション | [Gemini APIの音声生成](https://ai.google.dev/gemini-api/docs/speech-generation)。利用条件は提供元に従います。 |
| 冒頭の3D地図 | [Three.jsの同梱ライセンス](.claude/skills/council-video-design/references/setagaya-opening/three/LICENSE) と [OpenStreetMapの地図データ](https://www.openstreetmap.org/copyright)。 |


デザインの参照画像は [同梱した架空サンプル](.claude/skills/council-video-design/references/existing-video-frames/README.md) のフレームです。

## 同梱のサンプル

- 架空の質問と答弁の映像は `examples/make_demo_source.py` で描画しています。音声は架空の日本語台本を Gemini 3.8 Flash TTS の Leda で合成した付属素材です。サンプルの再書き出しでは保存済みの音声を使用します。[Gemini API音声生成](https://ai.google.dev/gemini-api/docs/speech-generation)
- `examples/sample-font.otf` は Noto Sans CJK JP Regular からサンプルに使う字を抜き出し、Marumie Sample に改名した書体です。[同梱のSIL Open Font License](examples/sample-font-OFL.txt)・[元の書体](https://github.com/notofonts/noto-cjk)
- 冒頭の地図には OpenStreetMap データを使っています。完成動画に付ける概要欄に出典とURLを載せてください。[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
