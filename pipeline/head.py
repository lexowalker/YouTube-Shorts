"""Talking-head master: every head frame of the program, cropped and framed the same way, in natural colour.

  python3 -I pipeline/head.py <slug> [--jobs 3]     -> .work/<slug>/head_master.mp4 (1080x1920, 30 fps, all-intra)

- Every head scene is framed the same way: the same full-height 9:16 crop, centred on his face. The crop stays
  fixed while he sits still and follows him slowly when he leans in to read (see face_tracks).
- The 4K source is HDR (HLG). It is converted to SDR with pipeline/hdr.py, not by raising saturation. An SDR source
  (e.g. an item whose best file is a 1080p BT.709 MKV) is passed through as it is.
- Frame f of head_master.mp4 is program frame f: segments are laid end to end exactly as the audio is cut.
Each segment is cached in .work/<slug>/head/, keyed by its times and crop, so changing one cut re-renders one piece.

Close-framed sources ("head_fit" in short.json, default 1.0):
  In the 4K Tao recordings his chin sits at about 60-65% of the frame height, just above the subtitles at 73%. In
  closer-framed recordings (e.g. the 2023 1080p conversations) it sits at about 80%, so subtitles at 73% would cover
  his mouth and beard. There is no picture below the frame to show instead, so the picture is made shorter: with
  "head_fit": 0.85 it fills the top 85% of the frame (the 9:16 crop becomes a little wider, still centred on his
  face, still the full height of the source), and the strip below continues the picture's own bottom edge (his
  sweater), defocused and falling into shadow. That strip lies under YouTube's Shorts overlay (bottom ~20%).
      python3 -I pipeline/head.py <slug> --measure     where his face sits in each segment, and a suggested head_fit
"""
import argparse, hashlib, json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import W, H, FPS, work_dir, source_path, source_info, load_spec, head_source
import hdr

CAPTION_TOP = 0.68   # top of a two-line subtitle centred at 73% of the height (render.Captions)


STRIP = "s3"   # version of extend_below, part of the head cache key: change it whenever the strip changes


def extend_below(pic, hc, med):
    """pic: (hc, W, 3) float32, the head picture filling the top of the frame; med: (3,) the sweater's colour,
    measured once for the whole Short (sweater_colour), so the strip never changes colour from frame to frame.
    Returns the full (H, W, 3) frame: the strip below continues the picture's bottom edge (his sweater), defocused,
    and falls off into shadow. Only the picture's own bottom rows are used, so nothing of his face is ever reflected
    into the strip, and a hand at the bottom edge is not smeared down into it."""
    import cv2
    ext = H - hc
    if ext <= 0:
        return pic
    med = np.float32(med)
    row = pic[hc - 24:hc].mean(0)                        # (W, 3): the picture's bottom edge
    # anything at the edge much lighter or darker than the sweater (a hand, a sleeve in light) is not continued
    off = np.abs((row - med) @ np.float32([0.299, 0.587, 0.114]))
    k = np.clip((off - 20) / 40, 0, 1)[:, None]
    row = row * (1 - k) + med * k
    edge = cv2.GaussianBlur(row[None], (0, 0), sigmaX=40, sigmaY=0.1)[0]
    u = np.clip(np.arange(ext, dtype=np.float32) / (0.6 * ext), 0, 1)
    u = (u * u * (3 - 2 * u))[:, None, None]
    strip = edge[None] * (1 - u) + med[None, None] * u   # the folds fade out into the plain sweater colour
    canvas = np.concatenate([pic, strip.astype(np.float32)], 0)
    blur = cv2.GaussianBlur(canvas, (0, 0), 18)
    y = np.arange(H, dtype=np.float32)
    w = np.clip((y - (hc - 50)) / 110, 0, 1)
    w = (w * w * (3 - 2 * w))[:, None, None]
    d = np.clip((y - hc) / ext, 0, 1)
    shade = (1 - 0.72 * d * d * (3 - 2 * d))[:, None, None]
    return (canvas * (1 - w) + blur * w) * shade


def sweater_colour(src, t0, grade, segments, lefts_per_seg, cw, sh, hc):
    """The colour the strip below the picture falls into: the median of the picture's bottom edge over three frames
    of every segment, after leaving out pixels far from the first estimate (hands, a sleeve in light). One colour for
    the whole Short: the per-frame median turned skin-coloured whenever his hands covered half the edge."""
    import cv2
    px = []
    for (s, e), lefts in zip(segments, lefts_per_seg):
        for q in (0.25, 0.5, 0.75):
            k = min(len(lefts) - 1, int(q * len(lefts)))
            x = int(round(lefts[k])) // 2 * 2
            r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{s + k / FPS - t0:.4f}", "-i", src, "-frames:v", "1",
                                "-vf", f"crop={cw}:{sh}:{x}:0,{grade}format=rgb24", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                               capture_output=True, check=True).stdout
            if len(r) < cw * sh * 3:
                continue
            fr = np.frombuffer(r[:cw * sh * 3], np.uint8).reshape(sh, cw, 3)
            pic = cv2.resize(fr, (W, hc), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
            px.append(pic[hc - 24:hc].mean(0))
    px = np.concatenate(px, 0)
    m = np.median(px, 0)
    near = np.abs((px - m) @ np.float32([0.299, 0.587, 0.114])) < 20
    return np.median(px[near], 0) if near.sum() > 100 else m


def measure(slug, spec):
    """Where his face sits in each segment (Haar face box, 2 samples a second), and the head_fit that keeps the
    bottom of the face box (lower lip / top of the beard) clear of the subtitles in most frames."""
    from facetrack import boxes
    info = source_info(source_path(slug))
    band = tuple(spec.get("face_x_band", (0.33, 0.86)))
    allb = []
    for a, b in spec["segments"]:
        r = [x for x in boxes(source_path(slug), a, b, info["w"], info["h"], band) if x[1] is not None]
        if not r:
            print(f"  {a:.2f}-{b:.2f}: no face found")
            continue
        bot = np.array([x[3] for x in r])
        allb += list(bot)
        print(f"  {a:.2f}-{b:.2f}: face centre x {np.median([x[1] for x in r]):.2f}, top {np.median([x[2] for x in r]):.2f}, "
              f"bottom {np.percentile(bot, 10):.2f}..{np.median(bot):.2f}..{np.percentile(bot, 90):.2f}")
    if allb:
        p75 = float(np.percentile(allb, 75))
        fit = min(1.0, np.floor(CAPTION_TOP / p75 * 100) / 100)
        print(f"face box bottom, 75th percentile: {p75:.2f} of the frame -> suggested head_fit {fit:.2f}"
              + ("" if fit < 1 else " (full height: no change needed)"))


def face_tracks(slug, spec, hinfo, cw):
    """Per segment: (times, crop-left px) samples. The crop is always the same size and always centred on his face.
    While he sits still the crop is fixed for the whole segment (his median position); when he leans in to read
    or shifts in his chair it follows him on a heavily smoothed path, so the frame drifts and never snaps."""
    from facetrack import track, RATE
    info = source_info(source_path(slug))
    scale = hinfo["w"] / info["w"]
    out = []
    for a, b in spec["segments"]:
        pts = track(source_path(slug), a - 1.0, b + 1.0, info["w"], info["h"], tuple(spec.get("face_x_band", (0.33, 0.86))))
        t = np.array([p[0] for p in pts])
        c = np.array([np.nan if p[1] is None else p[1] for p in pts])
        ok = ~np.isnan(c)
        c = (np.interp(t, t[ok], c[ok]) if ok.any() else np.full_like(t, info["w"] / 2)) * scale
        inside = (t >= a) & (t <= b)
        spread = np.percentile(c[inside], 95) - np.percentile(c[inside], 5)
        if spread < 0.08 * cw:
            c = np.full_like(c, np.median(c[inside]))
        else:
            sig = 1.5 * RATE
            k = np.exp(-0.5 * (np.arange(-3 * sig, 3 * sig + 1) / sig) ** 2)
            k /= k.sum()
            c = np.convolve(np.pad(c, len(k) // 2, mode="edge"), k, mode="valid")
        left = np.clip(c - cw / 2, 0, hinfo["w"] - cw)
        out.append((t, left, spread >= 0.08 * cw))
        print(f"  {a:.2f}-{b:.2f}: face spread {spread:.0f}px -> {'follows' if spread >= 0.08 * cw else 'fixed'}, left {left.min():.0f}..{left.max():.0f}", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--measure", action="store_true", help="report where his face sits and suggest a head_fit")
    a = ap.parse_args()
    spec, wd = load_spec(a.slug), work_dir(a.slug)
    if a.measure:
        return measure(a.slug, spec)
    src, t0 = head_source(a.slug)
    hinfo = source_info(src)
    sh = hinfo["h"]
    fit = float(spec.get("head_fit", 1.0))
    hc = H if fit >= 1.0 else round(H * fit) // 2 * 2   # height of the picture in the frame
    cw = round(sh * W / hc) // 2 * 2                     # = the 9:16 crop when hc == H
    hd = os.path.join(wd, "head")
    os.makedirs(hd, exist_ok=True)
    grade = (hdr.ffmpeg_filter(hdr.make_lut(os.path.join(wd, "hlg_to_sdr.cube"))) + ",") if hdr.is_hdr(src) else ""
    pix = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt",
                          "-of", "default=nw=1:nk=1", src], capture_output=True, text=True).stdout
    assert grade or "10" not in pix, "10-bit source but no HDR conversion: check hdr.is_hdr"
    print("HDR source: converting to SDR with pipeline/hdr.py" if grade else "SDR source: no colour conversion")
    if hc < H:
        print(f"head_fit {fit}: the picture fills the top {hc} px of the frame ({cw}x{sh} source crop); the strip below continues its bottom edge")
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "13", "-g", "1", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    tracks = face_tracks(a.slug, spec, hinfo, cw)

    jobs, p, all_lefts = [], 0.0, []
    for (s, e), (tt, left, moving) in zip(spec["segments"], tracks):
        f0, f1 = round(p * FPS), round((p + e - s) * FPS)
        p += e - s
        all_lefts.append(np.interp(s + np.arange(f1 - f0) / FPS, tt, left))
    sweater = None
    if hc < H:
        sweater = sweater_colour(src, t0, grade, spec["segments"], all_lefts, cw, sh, hc)
        print(f"strip colour (his sweater): RGB {sweater.round().astype(int).tolist()}")
    p = 0.0
    for (s, e), (tt, left, moving), lefts in zip(spec["segments"], tracks, all_lefts):
        f0, f1 = round(p * FPS), round((p + e - s) * FPS)
        p += e - s
        # full-height keys stay as they were, so caches stay valid; a fitted picture's key carries the strip's
        # version and colour, so a change to either re-renders it
        fitkey = "" if hc == H else f"-fit{hc}-{STRIP}-{'-'.join(str(int(round(v))) for v in sweater)}"
        key = hashlib.md5(f"v2-{bool(grade)}-{s:.3f}-{e:.3f}-{f1 - f0}-{hdr.LREF}-{hdr.KNEE}-{hdr.WMAX}-{hdr.CON}-{hdr.SAT}-{hdr.PIVOT}-{np.round(lefts).tobytes().hex()[:4000]}{fitkey}".encode()).hexdigest()[:10]
        jobs.append((s, e, f1 - f0, os.path.join(hd, f"{key}.mp4"), lefts, moving or hc < H))
    # the crops used, so hdr.py check can cut the very same picture from the source and compare
    json.dump({"source": src, "t0": t0, "cw": cw, "sh": sh, "hc": hc, "fit": fit,
               "segments": [{"src": [j[0], j[1]], "frames": j[2], "left": [round(float(x), 1) for x in j[4]]} for j in jobs]},
              open(os.path.join(wd, "head_crops.json"), "w"))

    def run(j):
        s, e, n, out, lefts, moving = j
        if os.path.exists(out):
            return
        tmp = out + ".tmp.mp4"
        inp = ["ffmpeg", "-v", "error", "-y", "-ss", f"{s - t0:.4f}", "-i", src, "-t", f"{e - s + 0.5:.3f}", "-an"]
        if not moving:
            x = int(round(lefts[0])) // 2 * 2
            vf = f"crop={cw}:{sh}:{x}:0,{grade}scale={W}:{H}:flags=lanczos,fps={FPS},tpad=stop_mode=clone:stop_duration=1,format=yuv420p"
            subprocess.run(inp + ["-vf", vf, "-frames:v", str(n)] + enc + [tmp], check=True)
        else:
            import cv2
            bx0 = max(0, int(lefts.min()) - 2) // 2 * 2
            bw = min(hinfo["w"], (int(np.ceil(lefts.max())) + cw + 4) // 2 * 2) - bx0
            vf = f"crop={bw}:{sh}:{bx0}:0,{grade}fps={FPS},tpad=stop_mode=clone:stop_duration=1"
            dec = subprocess.Popen(inp + ["-vf", vf, "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
            out_p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                                      "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"] + enc + [tmp], stdin=subprocess.PIPE)
            for k in range(n):
                buf = dec.stdout.read(bw * sh * 3)
                if len(buf) < bw * sh * 3:
                    break
                fr = np.frombuffer(buf, np.uint8).reshape(sh, bw, 3)
                m = np.float32([[1, 0, -(lefts[k] - bx0)], [0, 1, 0]])
                crop = cv2.warpAffine(fr, m, (cw, sh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                pic = cv2.resize(crop, (W, hc), interpolation=cv2.INTER_LANCZOS4)
                if hc < H:
                    pic = np.clip(extend_below(pic.astype(np.float32), hc, sweater) + 0.5, 0, 255).astype(np.uint8)
                out_p.stdin.write(pic.tobytes())
            out_p.stdin.close()
            out_p.wait()
            dec.wait()
        os.replace(tmp, out)
        print(f"  rendered {s:.2f}-{e:.2f}: {n} frames", flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(run, jobs))
    lst = os.path.join(hd, "list.txt")
    open(lst, "w").write("".join(f"file '{j[3]}'\n" for j in jobs))
    out = os.path.join(wd, "head_master.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out], check=True)
    n = int(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries",
                            "stream=nb_read_packets", "-of", "csv=p=0", out], capture_output=True, text=True).stdout.strip().strip(","))
    want = sum(j[2] for j in jobs)
    assert n == want, f"head master has {n} frames, expected {want}"
    print(f"{out}: {n} frames")


if __name__ == "__main__":
    main()
