"""Generate the fictional footage used by cuts.json."""
import argparse
import math
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent
MARKS = [
    ("通学路の横断歩道", "横断歩道を見やすくできる？"),
    ("議員役", "通学路の横断歩道"),
    ("現地で見ること", "見通しと車の通行を確認"),
    ("答弁役", "現地を確認"),
]


def scene(t, fonts):
    ix = min(int(t / 3.5), len(MARKS) - 1)
    elapsed = t - ix * 3.5
    canvas = Image.new("RGB", (540, 960), "#f3f8f6")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((30, 76, 239, 127), 12, fill="#134f40")
    draw.text((46, 87), "架空の区議会", font=fonts[0], fill="white")
    draw.rounded_rectangle((30, 143, 510, 245), 17, fill="white", outline="#d1e3dc", width=2)
    draw.text((50, 173), MARKS[ix][0], font=fonts[1], fill="#1c302a")

    # Original isometric shapes for a fictional, unlabelled neighbourhood.
    outline = [(72,451),(207,333),(466,416),(487,500),(347,656),(95,590)]
    draw.polygon([(x,y+20) for x,y in outline], fill="#638b7e")
    draw.polygon(outline, fill="#a9d8c1")
    draw.polygon([(120,470),(175,426),(432,512),(373,558)], fill="#526d80")
    for i in range(7):
        x, y = 240 + i*9, 476 + i*3
        draw.polygon([(x,y),(x+6,y+2),(x-12,y+14),(x-18,y+12)], fill="#f8fcfa")
    for x,y,scale in [(195,407,1),(325,445,.8),(354,565,.92),(146,543,.8)]:
        w,h = 38*scale,34*scale
        draw.polygon([(x,y),(x+w,y+12),(x+w,y+12+h),(x,y+h)], fill="#6883a3")
        draw.polygon([(x+w,y+12),(x+w+27*scale,y-5),(x+w+27*scale,y+h-5),(x+w,y+12+h)], fill="#4d6681")
        draw.polygon([(x,y),(x+27*scale,y-17),(x+w+27*scale,y-5),(x+w,y+12)], fill="#e0edf3")
    u = min(1.0, elapsed / 1.6)
    x, y = 259 - 17*u, 522 - 40*u
    draw.ellipse((x-8,y-9,x+8,y+7), fill="#fff5c5", outline="#90622b", width=2)
    if ix in (1,2):
        radius = 24 + 4*math.sin(t*5)**2
        draw.ellipse((250-radius,493-radius/2,250+radius,493+radius/2),outline="#fbe694",width=4)
    if ix in (0, 2):
        draw.rounded_rectangle((31, 738, 509, 833), 15, fill="white", outline="#d1e3dc", width=2)
        draw.text((270,786),MARKS[ix][1],font=fonts[2],fill="#20372f",anchor="mm")
    return canvas


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--font", type=Path, default=BASE / "sample-font.otf")
    parser.add_argument("--output", type=Path, default=BASE / "demo-source.mp4")
    args = parser.parse_args()
    fonts = [ImageFont.truetype(str(args.font), size) for size in (24,35,24)]
    encoder = subprocess.Popen([
        "ffmpeg","-nostdin","-v","error","-y","-f","rawvideo","-pixel_format","rgb24","-video_size","540x960",
        "-framerate","30","-i","-","-i",str(BASE / "audio/question.wav"),"-i",str(BASE / "audio/answer.wav"),
        "-filter_complex","[1:a]adelay=3650[q];[2:a]adelay=10650[a];[q][a]amix=normalize=0,apad,atrim=duration=14[audio]",
        "-map","0:v","-map","[audio]","-c:v","libx264","-c:a","aac","-pix_fmt","yuv420p","-preset","veryfast","-threads","2",
        "-movflags","+faststart",str(args.output),
    ], stdin=subprocess.PIPE)
    with encoder.stdin as pipe:
        for frame in range(14 * 30):
            pipe.write(scene(frame / 30, fonts).tobytes())
    if encoder.wait():
        raise SystemExit("サンプルを生成できませんでした。")


if __name__ == "__main__":
    main()
