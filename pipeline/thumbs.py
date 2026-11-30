"""Thumbnails.

  python3 -I pipeline/thumbs.py faces <slug> [--step 2] [--top 24]
      Scores frames (frontal face, both eyes found, sharpness) and writes a labelled contact sheet of the best
      -> .work/<slug>/face_sheet.jpg. Then look around the best few at 0.25 s steps for eyes open, mouth at rest.
  python3 -I pipeline/thumbs.py face <slug> <seconds> [--text "Readings from the|Tao Te Ching"]
      House face thumbnail: 9:16 crop centred on the face, rice-paper band with the text in EB Garamond and the seal
      -> shorts/<slug>/thumbnails/thumbnail_face.jpg
  python3 -I pipeline/thumbs.py cover <slug> <image>
      Book cover, scaled to fill 1080x1920 (centre-cropped), nothing added -> shorts/<slug>/thumbnails/thumbnail_book_cover.jpg
  python3 -I pipeline/thumbs.py poster <slug> <name> --pics <pic> [<pic>] --text "line|a *key* line|line"
                                 [--style band|ink|fade] [--y 0.5] [--tilt -5] [--size 0] [--seam 0.5]
      Message thumbnail for general Shorts: one picture full-bleed, or two split on a slanted seam, with the
      Short's message in big EB Garamond across the middle (*word* = accent colour). A pic is
      head:<program seconds>[@fx,fy,zoom] (a frame of the Short's own colour-converted head shots) or
      img:<image key>[@fx,fy,zoom] (a picture already in the image cache); fx,fy is the point to keep in view.
      band = off-white text on a slanted ink band; ink = dark text straight on a pale area of the picture;
      fade = the pictures sink into ink along the seam (the elegant one). A line may start with "<scale>:" to
      set its size against the main line (0.3:NO LONGER THE); lines under half size are letterspaced.
      -> shorts/<slug>/thumbnails/thumbnail_<name>.jpg
"""
import argparse, os, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import W, H, FONT_SEMI, FONT_MED, OFFWHITE, INK, CINNABAR, OCHRE, IMG_DIR, work_dir, short_dir, source_path, source_info, head_source


def grab(src, t, info):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", src, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(info["h"], info["w"], 3)


def faces(slug, step, top):
    import cv2
    src, info = source_path(slug), source_info(source_path(slug))
    sw, sh = info["w"], info["h"]
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", src, "-vf", f"fps=1/{step}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE)
    face = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    eyes = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye_tree_eyeglasses.xml")
    res, i = [], 0
    while True:
        b = p.stdout.read(sw * sh * 3)
        if len(b) < sw * sh * 3:
            break
        g = cv2.cvtColor(np.frombuffer(b, np.uint8).reshape(sh, sw, 3), cv2.COLOR_BGR2GRAY)
        fs = [f for f in face.detectMultiScale(g, 1.1, 6, minSize=(sh // 5, sh // 5)) if 0.33 * sw < f[0] + f[2] / 2 < 0.86 * sw]
        if fs:
            x, y, w, h = max(fs, key=lambda f: f[2])
            if len(eyes.detectMultiScale(g[y:y + 2 * h // 3, x:x + w], 1.1, 6, minSize=(w // 10, w // 10))) >= 2:
                res.append((cv2.Laplacian(g[y:y + h, x:x + w], cv2.CV_64F).var(), i * step, x + w / 2))
        i += 1
    res.sort(reverse=True)
    tiles = []
    for k, (sharp, t, cx) in enumerate(res[:top]):
        cw = round(sh * 9 / 16)
        left = int(min(max(cx - cw / 2, 0), sw - cw))
        im = Image.fromarray(grab(src, t, info)).crop((left, 0, left + cw, sh)).resize((270, 480))
        ImageDraw.Draw(im).text((6, 6), f"{t:.1f}s", fill=(255, 255, 0))
        tiles.append(im)
        print(f"{t:.1f}s sharp={sharp:.0f}")
    cols = 8
    sheet = Image.new("RGB", (270 * cols, 480 * ((len(tiles) + cols - 1) // cols)))
    for k, im in enumerate(tiles):
        sheet.paste(im, (270 * (k % cols), 480 * (k // cols)))
    out = os.path.join(work_dir(slug), "face_sheet.jpg")
    sheet.save(out, quality=85)
    print(out)


def face_thumb(slug, t, text):
    import cv2
    from facetrack import track
    src, info = source_path(slug), source_info(source_path(slug))
    sw, sh = info["w"], info["h"]
    cw = round(sh * 9 / 16)
    cxs = [c for _, c in track(src, t - 0.5, t + 0.5, sw, sh) if c is not None]
    cx = float(np.median(cxs)) if cxs else sw / 2
    left = int(min(max(cx - cw / 2, 0), sw - cw))
    hsrc, t0 = head_source(slug)
    hinfo = source_info(hsrc)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", hsrc],
                               capture_output=True, text=True).stdout or 0)
    if hsrc != src and 0 <= t - t0 < dur:
        # the frame is inside the high-resolution window (fetch_hires.py): crop the same place there
        k = hinfo["w"] / sw
        hcw = round(hinfo["h"] * 9 / 16)
        hleft = int(min(max(cx * k - hcw / 2, 0), hinfo["w"] - hcw))
        img = Image.fromarray(grab(hsrc, t - t0, hinfo)).crop((hleft, 0, hleft + hcw, hinfo["h"])).resize((W, H), Image.LANCZOS)
    else:
        img = Image.fromarray(grab(src, t, info)).crop((left, 0, left + cw, sh)).resize((W, H), Image.LANCZOS)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=40, threshold=2))  # still image: a touch of crispness
    # rice-paper band in the middle of the frame, so the text survives any crop YouTube applies
    d = ImageDraw.Draw(img, "RGBA")
    top, bot = 1150, 1520
    d.rectangle([0, top, W, bot], fill=OFFWHITE + (238,))
    for y in (top, bot):
        d.line([0, y, W, y], fill=(0xB9, 0xAE, 0x9C, 255), width=2)
    small_line, big_line = text.split("|")
    d.text((W // 2, top + 88), small_line, font=ImageFont.truetype(FONT_MED, 64), fill=(0x55, 0x4C, 0x42), anchor="mm")
    d.text((W // 2, top + 205), big_line, font=ImageFont.truetype(FONT_SEMI, 150), fill=INK, anchor="mm")
    s = 40
    sx, sy = W // 2 - s // 2, bot - 70
    d.rectangle([sx, sy, sx + s, sy + s], fill=CINNABAR)
    d.rectangle([sx + 6, sy + 6, sx + s - 6, sy + s - 6], outline=OFFWHITE, width=2)
    out_dir = os.path.join(short_dir(slug), "thumbnails")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "thumbnail_face.jpg")
    img.save(out, quality=95)
    print(out, f"frame {t}s, crop left {left}")


def cover_thumb(slug, path):
    im = Image.open(path).convert("RGB")
    big = im.resize((max(W, round(im.width * H / im.height)), max(H, round(im.height * W / im.width))), Image.LANCZOS)
    x, y = (big.width - W) // 2, (big.height - H) // 2
    out_dir = os.path.join(short_dir(slug), "thumbnails")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "thumbnail_book_cover.jpg")
    big.crop((x, y, x + W, y + H)).save(out, quality=95)
    print(out, f"source {im.size}", "(low resolution: will look soft at full size)" if im.height < 1200 else "")


def _pic(slug, spec):
    kind, _, rest = spec.partition(":")
    arg, _, foc = rest.partition("@")
    fx, fy, zoom = [float(v) for v in foc.split(",")] if foc else (0.5, 0.5, 1.0)
    if kind == "head":
        src = os.path.join(work_dir(slug), "head_master.mp4")
        im = Image.fromarray(grab(src, float(arg), source_info(src)))
    else:
        im = Image.open(os.path.join(IMG_DIR, arg + "_full.jpg")).convert("RGB")
    return im, fx, fy, zoom


def _cover(im, bw, bh, fx, fy, zoom):
    """Fill a bw x bh box, keeping the point (fx, fy) of the picture as near the box centre as the edges allow."""
    k = max(bw / im.width, bh / im.height) * zoom
    big = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    x = int(min(max(fx * big.width - bw / 2, 0), big.width - bw))
    y = int(min(max(fy * big.height - bh / 2, 0), big.height - bh))
    return big.crop((x, y, x + bw, y + bh))


def poster(slug, name, pics, text, style, ypos, tilt, size, seam):
    import math
    pics = [_pic(slug, s) for s in pics]
    slope = math.tan(math.radians(-tilt))  # the seam and the text share one slant
    if len(pics) == 1:
        img = _cover(pics[0][0], W, H, *pics[0][1:])
    else:
        lap = int(abs(slope) * W / 2) + 4
        cut = round(seam * H)
        img = Image.new("RGB", (W, H))
        img.paste(_cover(pics[0][0], W, cut + lap, *pics[0][1:]), (0, 0))
        low = _cover(pics[1][0], W, H - cut + lap, *pics[1][1:])
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).polygon([(0, cut + slope * W / 2), (W, cut - slope * W / 2), (W, H), (0, H)], fill=255)
        lowfull = Image.new("RGB", (W, H))
        lowfull.paste(low, (0, cut - lap))
        img.paste(lowfull, (0, 0), mask)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=40, threshold=2))
    # the text: each line may start with "<scale>:" (0.3:NO LONGER THE); lines under half size are letterspaced
    rows = []
    for l in text.split("|"):
        head, sep, rest = l.partition(":")
        try:
            rows.append((float(head), rest))
        except ValueError:
            rows.append((1.0, l))

    def measure(sz):
        out = []
        for sc, l in rows:
            f = ImageFont.truetype(FONT_SEMI if sc >= 0.5 else FONT_MED, max(8, round(sz * sc)))
            tr = round(sz * sc * 0.16) if sc < 0.5 else 0
            plain = l.replace("*", "")
            bb = f.getbbox(plain, anchor="ls")  # ink above and below the baseline: lines are stacked by what is seen
            out.append((f, tr, f.getlength(plain) + tr * (len(plain) - 1), bb[3] - bb[1], -bb[1]))
        return out
    if not size:
        size = 520
        while max(m[2] for m in measure(size)) > 0.86 * W:
            size -= 4
    ms = measure(size)
    gaps = [round(0.26 * size)] * (len(ms) - 1)  # equal space between the ink of every line
    th = sum(m[3] for m in ms) + sum(gaps)
    pad = round(size * 0.26)
    bh = th + 2 * pad
    fg, acc = (INK, CINNABAR) if style == "ink" else (OFFWHITE, OCHRE)
    cy = round(ypos * H)
    if style == "fade":
        # the pictures sink into ink along the slanted seam: no hard band, a soft dark river for the text
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        dist = np.abs((yy - cy) + slope * (xx - W / 2)) * math.cos(math.radians(tilt))
        a = np.clip((bh / 2 + 70 - dist) / 150, 0, 1)
        a = (a * a * (3 - 2 * a) * 0.97)[..., None]
        vig = 1 - 0.30 * np.clip(((xx - W / 2) / (W / 2)) ** 2 * 0.6 + ((yy - H / 2) / (H / 2)) ** 4 * 0.8, 0, 1)[..., None]
        arr = np.asarray(img, np.float32) * vig
        img = Image.fromarray((arr * (1 - a) + np.array(INK, np.float32) * a).clip(0, 255).astype(np.uint8))
    L = Image.new("RGBA", (W * 2, bh + 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    if style == "band":
        d.rectangle([0, 100, W * 2, 100 + bh], fill=INK + (242,))
        for yy_ in (100, 100 + bh):
            d.line([0, yy_, W * 2, yy_], fill=OCHRE + (255,), width=6)
    y = 100 + pad
    for i, ((sc, l), (f, tr, wid, hgt, asc)) in enumerate(zip(rows, ms)):
        x = W - wid / 2
        for j, part in enumerate(l.split("*")):
            col = (acc if j % 2 else fg) + (255,)
            if tr:
                for ch in part:
                    d.text((x, y + asc), ch, font=f, fill=col, anchor="ls")
                    x += f.getlength(ch) + tr
            else:
                d.text((x, y + asc), part, font=f, fill=col, anchor="ls")
                x += f.getlength(part)
        if style == "fade" and sc < 0.5:  # hairlines either side of a small letterspaced line
            for x0, x1 in ((W - 0.43 * W, W - wid / 2 - 30), (W + wid / 2 + 30, W + 0.43 * W)):
                if x1 > x0:
                    d.line([x0, y + asc * 0.5, x1, y + asc * 0.5], fill=OCHRE + (200,), width=3)
        y += hgt + (gaps[i] if i < len(gaps) else 0)
    L = L.rotate(tilt, resample=Image.BICUBIC, expand=True)
    img.paste(L, (W // 2 - L.width // 2, cy - L.height // 2), L)
    out_dir = os.path.join(short_dir(slug), "thumbnails")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"thumbnail_{name}.jpg")
    img.save(out, quality=95)
    print(out, f"text {size}px")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["faces", "face", "cover", "poster"])
    ap.add_argument("slug")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--step", type=float, default=2.0)
    ap.add_argument("--top", type=int, default=24)
    ap.add_argument("--text", default="Readings from the|Tao Te Ching")
    ap.add_argument("--pics", nargs="+")
    ap.add_argument("--style", choices=["band", "ink", "fade"], default="band")
    ap.add_argument("--y", type=float, default=0.5)
    ap.add_argument("--tilt", type=float, default=-5)
    ap.add_argument("--size", type=int, default=0)
    ap.add_argument("--seam", type=float, default=0.5)
    a = ap.parse_args()
    if a.cmd == "faces":
        faces(a.slug, a.step, a.top)
    elif a.cmd == "poster":
        poster(a.slug, a.arg, a.pics, a.text, a.style, a.y, a.tilt, a.size, a.seam)
    elif a.cmd == "face":
        face_thumb(a.slug, float(a.arg), a.text)
    else:
        cover_thumb(a.slug, a.arg)
