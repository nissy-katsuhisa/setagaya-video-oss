"""Render the reusable five-second Setagaya opening."""
import argparse
import base64
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
FPS = 30
FRAMES = 5 * FPS


class AssetHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        # Rendering samples the page once and takes 150 frames from the same session.
        pass


def render(output, theme, chromium):
    handler = partial(AssetHandler, directory=ROOT)
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
        "-vcodec", "png", "-i", "-", "-an", "-vf", "scale=1080:1920:flags=lanczos,setsar=1",
        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-metadata", "comment=Map data © OpenStreetMap contributors, https://www.openstreetmap.org/copyright",
    ]
    if chromium:
        browser_options = {"executable_path": chromium}
    else:
        browser_options = {}
    if sys.platform.startswith("linux"):
        browser_options["args"] = [
            "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
        ]
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), handler) as server,
        sync_playwright() as playwright,
        tempfile.TemporaryDirectory(dir=output.parent) as temporary,
    ):
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            browser = playwright.chromium.launch(**browser_options)
            try:
                page = browser.new_page(viewport={"width": 720, "height": 1280})
                url = f"http://127.0.0.1:{server.server_port}/composition.html"
                page.goto(f"{url}?theme={theme}" if theme else url)
                page.wait_for_function('typeof window.drawMap === "function"')
                target = Path(temporary) / "opening.mp4"
                with subprocess.Popen(command + [str(target)], stdin=subprocess.PIPE) as encoder:
                    with encoder.stdin as pipe:
                        for index in range(FRAMES):
                            frame = page.evaluate("t => window.drawMap(t)", index / FPS)
                            pipe.write(base64.b64decode(frame))
                    if encoder.wait():
                        raise RuntimeError("FFmpegの書き出しに失敗しました")
                target.replace(output)
            finally:
                browser.close()
        finally:
            server.shutdown()
            worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--theme", help="themes/ にある .js ファイルの名前")
    parser.add_argument("--chromium", default=shutil.which("chromium"), help="Chromiumの実行ファイル")
    args = parser.parse_args()
    if args.theme and (
        not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", args.theme)
        or not (ROOT / "themes" / f"{args.theme}.js").is_file()
    ):
        parser.error("--theme は themes/ にあるファイル名を指定してください")
    output = args.output.resolve()
    if output.suffix.lower() != ".mp4":
        parser.error("--output は .mp4 を指定してください")
    output.parent.mkdir(parents=True, exist_ok=True)
    render(output, args.theme, args.chromium)
    print(output)


if __name__ == "__main__":
    main()
