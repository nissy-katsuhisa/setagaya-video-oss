# 世田谷区の俯瞰アニメーション

[書き出し済みの背景MP4](setagaya-opening-base.mp4)。1080×1920・30fps・5秒の無音素材。等々力の踏切の冒頭で使った地図を、学校給食室と再開発の編集版で使ったカメラの動きで書き出している。濃紺のシリーズ名、テーマタイトル、ナレーション、解説役は、今回の構成に合わせて合成する。

| 時間 | 画面 |
| --- | --- |
| 0.00〜0.90秒 | 東京23区を斜め上から映す。濃紺のシリーズ名とテーマを上部に配置する。 |
| 0.90〜2.00秒 | 緑色の世田谷区へ寄る。題材の模型をこの移動に合わせて登場させる。 |
| 2.00〜5.00秒 | 区の輪郭を背景に、題材の動きを同じ視点で見せる。地図と模型が同居した画面から議会映像に切り替える。 |

## 題材の模型を追加する

`themes/school-lunch.js` は、既存の学校給食室動画で使った模型と動きの例。給食室が立ち上がり、トレーに食事が順に載る。新しい題材は、このファイルを参考に `themes/` に別の名前で置く。 `createTheme` から時刻を受け取る関数を返し、渡された同じ3Dシーンに模型を置く。時刻ごとに模型の表示、位置、大きさを更新し、ラベルがあれば `[文字, 画面座標]` を配列で返す。共有の地図とカメラは `composition.html` にある。

このフォルダで、PythonのPlaywright、Chromium、FFmpegを用意して実行する。

```sh
python -m pip install playwright
python -m playwright install chromium
python render_opening.py --output /tmp/setagaya-opening.mp4
python render_opening.py --theme school-lunch --output /tmp/school-lunch-opening.mp4
```

Chromiumが既にPATHにある場合はその実行ファイルを使う。`--chromium` で別の実行ファイルを指定できる。完成した動画では、開始時点・2秒前後・切り替え直前を [参考画像01・02](../existing-video-frames/README.md) と見比べ、地図の輪郭と模型が同時に読めるよう位置を調整する。

## 出典

地図の境界はシリーズで使用してきた OpenStreetMap データ。 `hook/map.json` に23区の輪郭・中心点と元のカメラ参照点を収録している。地図の出典とリンクは構成書と公開時の概要欄に記載する。背景MP4のメタデータにも記録する。 [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)

Three.jsのライセンスは同梱の [LICENSE](three/LICENSE) を参照。
