"""Render a local, deterministic Three.js scene to a silent V2 MP4."""
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread


class SceneHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


@contextmanager
def scene_server(directory):
    handler = partial(SceneHandler, directory=str(directory))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


def renderer():
    chromium = os.environ.get("CHROMIUM_BIN") or shutil.which("chromium")
    if not chromium or not shutil.which("ffmpeg"):
        raise ValueError("CloudのChromiumとFFmpegを確認してください")
    from playwright.sync_api import sync_playwright

    return chromium, sync_playwright


def render(package, frames):
    if type(frames) is not int or frames < 1:
        raise ValueError("実測音声のフレーム数を指定してください")
    chromium, sync_playwright = renderer()
    from playwright.sync_api import Error as BrowserError
    directory = package / "scene"
    output = package / "silent.mp4"
    if output.exists() or not (directory / "index.html").is_file():
        raise ValueError("新規のThree.jsシーンと空いている出力先が必要です")
    with TemporaryDirectory(dir=package) as temp, scene_server(directory) as url, sync_playwright() as pw:
        staged = Path(temp) / output.name
        browser = None
        try:
            browser = pw.chromium.launch(executable_path=chromium, args=[
                "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-dev-shm-usage",
            ])
            page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1,
                                    service_workers="block")
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
            page.goto(url + "index.html", wait_until="load")
            page.wait_for_function("window.ready === true && typeof window.renderFrame === 'function'")
            command = [
                "ffmpeg", "-nostdin", "-v", "error", "-f", "image2pipe", "-framerate", "30",
                "-vcodec", "mjpeg", "-i", "-", "-an", "-c:v", "libx264", "-preset", "fast",
                "-crf", "20", "-threads", "2", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(staged),
            ]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as encoder:
                try:
                    for frame in range(frames):
                        page.evaluate("(frame) => window.renderFrame(frame)", frame)
                        encoder.stdin.write(page.screenshot(type="jpeg", quality=94))
                finally:
                    encoder.stdin.close()
                if encoder.wait():
                    raise ValueError("Cloudで無音映像を書き出せませんでした")
        except BrowserError:
            raise ValueError("CloudのChromiumでThree.jsシーンを描画できません") from None
        finally:
            if browser:
                browser.close()
        staged.replace(output)
