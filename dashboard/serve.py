"""Serve the generated dashboard with seekable MP4 playback."""
import argparse
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re


class DashboardHandler(SimpleHTTPRequestHandler):
    def send_head(self):
        request = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        self.byte_range = None
        if not request or not path.is_file() or path.suffix != ".mp4":
            return super().send_head()
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", request)
        length = path.stat().st_size
        if match and match[1]:
            first = int(match[1])
            last = min(length - 1, int(match[2])) if match[2] else length - 1
        elif match and match[2]:
            first, last = max(0, length - int(match[2])), length - 1
        else:
            first, last = 0, -1
        if not 0 <= first <= last < length:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{length}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        source = path.open("rb")
        source.seek(first)
        self.byte_range = (first, last)
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Content-Range", f"bytes {first}-{last}/{length}")
        self.end_headers()
        return source

    def copyfile(self, source, outputfile):
        if self.byte_range is None:
            super().copyfile(source, outputfile)
            return
        first, last = self.byte_range
        remaining = last - first + 1
        while remaining:
            chunk = source.read(min(remaining, 128 * 1024))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)


def main(directory=Path(__file__).with_name("dist")):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not (directory / "index.html").is_file():
        parser.exit(1, "Run python build.py first.\n")
    handler = partial(DashboardHandler, directory=directory)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"http://localhost:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
