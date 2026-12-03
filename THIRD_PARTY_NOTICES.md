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

ダッシュボードとfaviconのアイコンは世田谷区の輪郭を簡略化した図です。 [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)

既存作品から切り出したデザイン参照画像の出典は、[画像別の元動画と時刻](.claude/skills/council-video-design/references/existing-video-frames/README.md) に記載しています。議会映像の静止画は元の利用条件に従います。
