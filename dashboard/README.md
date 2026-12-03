# ローカルダッシュボード

カタログに登録したMP4、構成書、収集データを閲覧します。Python 3.10以上とffprobe・FFmpegをPATHに用意します。

```sh
python dashboard/build.py
python dashboard/serve.py
```

[localhost:8765](http://localhost:8765/) で開けます。出力先は `dashboard/dist/` です。制作済みの動画や資料を表示するには、カタログのパスを指定します。

```sh
python dashboard/build.py local/catalog.json
```

[カタログ例](../video-toolkit/examples/catalog.json) のファイルパスはカタログからの相対パスです。登録するMP4や資料をカタログと同じディレクトリ内に置いてください。ルートの `python build.py local/catalog.json` と `python serve.py` は従来どおり `dist/` を使います。
