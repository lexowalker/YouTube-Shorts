"""HDR (HLG, BT.2020) to SDR (BT.709) conversion for the 4K source files.

The phone records 10-bit HLG. Decoded as ordinary video it looks grey and washed out, because HLG code values are
not BT.709 code values. This converts properly instead of boosting saturation:

  HLG signal -> scene light (inverse OETF) -> display light (the HLG OOTF, gamma 1.2 at 1000 nits)
  -> BT.2020 to BT.709 primaries -> SDR white set at LREF nits -> a tone curve on luminance (hue kept) with a
  soft highlight shoulder -> BT.709 / gamma 2.4 encoding.

The numbers are not taste: they are fitted so the result matches the original video as it looks on YouTube. Two
earlier settings were rejected by the user as pale and faded (a darker rendering at 750 and 900 nits white): the
original is a bright, warm, high-key picture.

make_lut() bakes the conversion into a 65-point 3D LUT (.cube) that ffmpeg applies with lut3d on full-range R'G'B'.
"""
import os
import numpy as np

A, B, C = 0.17883277, 0.28466892, 0.55991073
M2020_709 = np.array([[1.660491, -0.587641, -0.072850],
                      [-0.124550, 1.132900, -0.008349],
                      [-0.018151, -0.100579, 1.118730]], np.float32)
LW, GAMMA = 1000.0, 2.4
# Fitted to the original video as the user sees it (their screenshot of 10 Nov 2026): skin, sweater, chair, hair,
# beard and the dark shelves of the same shot land within about 2% of that picture.
LREF = 386.0    # nits shown as SDR white
CON, PIVOT = 0.98, 0.17   # contrast about a pivot, on luminance
KNEE, WMAX = 0.35, 0.79   # highlight shoulder: luminance above KNEE rolls off towards WMAX
SAT = 1.065     # colourfulness after the shoulder, so bright skin keeps its warmth
LUM709 = np.array([0.2126, 0.7152, 0.0722], np.float32)


def hlg_to_sdr(v):
    """v: HLG BT.2020 R'G'B' signal, float 0..1, shape (..., 3) -> SDR BT.709 R'G'B', float 0..1."""
    v = np.clip(v, 0, 1).astype(np.float32)
    e = np.where(v <= 0.5, v * v / 3.0, (np.exp((v - C) / A) + B) / 12.0)       # inverse OETF: scene light
    ys = (e @ np.array([0.2627, 0.6780, 0.0593], np.float32))[..., None]
    d = LW * np.power(np.maximum(ys, 1e-6), 0.2) * e                            # OOTF: display light, nits
    x = np.maximum(d @ M2020_709.T, 0) / LREF                                   # BT.709 primaries, SDR white
    y = (x @ LUM709)[..., None]
    y2 = PIVOT * np.power(np.maximum(y, 1e-6) / PIVOT, CON)
    y2 = np.where(y2 <= KNEE, y2, KNEE + (WMAX - KNEE) * (1 - np.exp(-(y2 - KNEE) / (WMAX - KNEE))))
    x = x * (y2 / np.maximum(y, 1e-6))                                          # tone curve, hue kept
    x = y2 + (x - y2) * SAT
    return np.power(np.clip(x, 0, 1), 1 / GAMMA)


def make_lut(path, n=65):
    g = np.linspace(0, 1, n, dtype=np.float32)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")  # .cube order: red changes fastest
    out = hlg_to_sdr(np.stack([r, gg, b], -1).reshape(-1, 3))
    with open(path, "w") as f:
        f.write(f"TITLE \"HLG BT.2020 to SDR BT.709\"\nLUT_3D_SIZE {n}\n")
        f.write("\n".join(f"{p[0]:.6f} {p[1]:.6f} {p[2]:.6f}" for p in out) + "\n")
    return path


# ffmpeg filters: limited-range BT.2020 Y'CbCr -> full-range R'G'B' (still HLG), then the LUT
def ffmpeg_filter(lut):
    return f"zscale=min=2020_ncl:rin=tv:m=gbr:r=pc,format=gbrp16le,lut3d=file={lut}:interp=tetrahedral,scale=out_color_matrix=bt709:out_range=tv,format=yuv444p16le"


def is_hdr(path):
    import subprocess
    t = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer",
                        "-of", "default=nw=1:nk=1", path], capture_output=True, text=True).stdout
    # (csv output can carry a trailing comma: that once made this return False, and three renders went out
    # unconverted and washed out)
    return t.strip().strip(",").strip() in ("arib-std-b67", "smpte2084")


def check(slug, final=False):
    """python3 -I pipeline/hdr.py check <slug> [--final]
    Proves the head shots are in natural colour. Takes a frame from the middle of the first head scene of the
    rendered head master (or, with --final, of the delivered mp4), cuts the very same picture from the source with
    the crop head.py used (.work/<slug>/head_crops.json), and compares the two above the subtitles. Writes
    .work/<slug>/colour_check.jpg.

    HDR (HLG) source: the raw decode of the source is pale (mean saturation about 0.12 on the 4K Tao set); the
    original as seen on YouTube and a correct conversion sit near 0.19-0.20. FAIL if the render is as pale as the
    raw decode. The sheet also shows the user's reference of the original (docs/reference/head-colour-original.webp):
    skin should be warm, the sweater mid grey, the shelves black.
    SDR source (BT.709, 8-bit): the source already is the original's colour, so the render must match it. FAIL if
    the channels move apart (one channel's mean difference more than 0.8 levels from the others'), any channel's
    mean is more than 3 levels off, or the mean saturation of lit pixels is more than 2.5% off. Measured on six
    frames of the first 1080p source: a BT.601/709 matrix mix-up shifts blue against red and green (imbalance
    1.35-1.69 levels; saturation only about -4%, which the render's own +1-2% partly cancels); a limited/full range
    mix-up moves the means by 3-7 levels and saturation by about 11%. The correct render: imbalance 0.2 (head
    master) to 0.5 (delivered mp4), means within 2.5 levels, saturation +1.0 to +1.7%. It compares with the
    closest of three source frames, since a 24 fps source lands within one source frame of the 30 fps render.
    (The HDR figures above, 0.12 and 0.19-0.20, were measured on the whole frame; the check now measures the top
    62% of the head crop, which has not been re-measured on a 4K Short.)"""
    import json, os, subprocess, sys
    from PIL import Image
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from common import work_dir, short_dir, REPO, W, H, FPS
    wd = work_dir(slug)
    if not os.path.exists(os.path.join(wd, "head_crops.json")):
        sys.exit(f"no {os.path.join(wd, 'head_crops.json')}: run head.py {slug} first (it records the crops it used)")
    hc = json.load(open(os.path.join(wd, "head_crops.json")))
    src, t0, cw, sh, hpic = hc["source"], hc["t0"], hc["cw"], hc["sh"], hc["hc"]
    segs = [g["src"] for g in hc["segments"]]
    joins = [0.0]
    for a, b in segs:
        joins.append(joins[-1] + b - a)
    # the middle of the first head scene (else of the first segment)
    tp = min(2.5, joins[1] / 2)
    edl_path = os.path.join(wd, "edl.json")
    if os.path.exists(edl_path):
        heads = [x for x in json.load(open(edl_path))["scenes"] if x["kind"] == "head"]
        if heads:
            tp = (heads[0]["t0"] + heads[0]["t1"]) / 2
    f = int(round(tp * FPS))
    k = max(i for i in range(len(segs)) if round(joins[i] * FPS) <= f)
    a, b = segs[k]
    fk = f - round(joins[k] * FPS)
    left = hc["segments"][k]["left"][min(fk, len(hc["segments"][k]["left"]) - 1)]
    ts = a + fk / FPS
    rh = round(960 * hpic / H)      # height of the head picture in the 540x960 comparison frames

    def grab(args, vf, h=960, bt709=True):
        # the renders are BT.709; an HDR source is decoded with its own (BT.2020) matrix, as before
        vf += ",scale=in_color_matrix=bt709:in_range=tv,format=rgb24" if bt709 else ""
        raw = subprocess.run(["ffmpeg", "-v", "error"] + args + ["-frames:v", "1", "-vf", vf,
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(h, 540, 3)

    def sat(x):
        x = x.astype(np.float32) / 255
        return float(((x.max(-1) - x.min(-1)) / np.maximum(x.max(-1), 1e-6)).mean())
    def sat_lit(x):
        x = x.astype(np.float32) / 255
        mx = x.max(-1)
        return float(((mx - x.min(-1)) / np.maximum(mx, 1e-6))[mx > 0.1].mean())
    video = os.path.join(short_dir(slug), f"{slug}.mp4") if final else os.path.join(wd, "head_master.mp4")
    done = grab(["-ss", f"{(f - 0.25) / FPS:.4f}", "-i", video], "scale=540:960")   # frame f, not f + 1 when f / FPS rounds up
    x = int(round(left)) // 2 * 2
    hdr_src = is_hdr(src)
    rawf = grab(["-ss", f"{ts - t0:.4f}", "-i", src], f"crop={cw}:{sh}:{x}:0,scale=540:{rh}", rh, bt709=not hdr_src)
    if not hdr_src:
        # a 24 fps source lands within one source frame of a 30 fps render: compare with the closest of the three
        # (a fast gesture otherwise skews the means)
        near = [rawf] + [grab(["-ss", f"{ts - t0 + d:.4f}", "-i", src], f"crop={cw}:{sh}:{x}:0,scale=540:{rh}", rh)
                         for d in (-1 / 24, 1 / 24)]
        rawf = min(near, key=lambda c: float(np.mean((c[:int(rh * 0.7)].astype(np.float32)
                                                       - done[:int(rh * 0.7)].astype(np.float32)) ** 2)))
    rawf = np.concatenate([rawf, np.zeros((960 - rh, 540, 3), np.uint8)], 0)
    cmp_h = int(960 * 0.62)          # compare above the subtitles (and above any strip below the picture)
    cols = [rawf, done]
    if hdr_src:
        ref = Image.open(os.path.join(REPO, "docs", "reference", "head-colour-original.webp")).convert("RGB")
        cols = [np.asarray(ref.crop((455, 0, 1100, 1146)).resize((540, 960)))] + cols
    Image.fromarray(np.concatenate(cols, 1)).save(os.path.join(wd, "colour_check.jpg"), quality=90)
    what = "delivered mp4" if final else "rendered head master"
    print(f"{os.path.join(wd, 'colour_check.jpg')}: " + ("original (reference) | " if hdr_src else "")
          + f"source decode | {what} (program {f / FPS:.2f} s = source {ts:.2f} s)")
    r, d = rawf[:cmp_h].astype(np.float32), done[:cmp_h].astype(np.float32)
    s_raw, s_done = sat(r), sat(d)
    if hdr_src:
        s_ref = sat(cols[0])
        print(f"mean saturation: reference {s_ref:.3f}, raw decode {s_raw:.3f}, rendered {s_done:.3f}")
        if s_done < s_raw * 1.25:
            sys.exit("FAIL: the rendered head shots are as pale as the raw HDR decode. The conversion was not applied.")
        print("OK: the head shots are converted")
        return
    dm = d.reshape(-1, 3).mean(0) - r.reshape(-1, 3).mean(0)
    # saturation of lit pixels only: in near-black pixels (max - min) / max is mostly encoding noise
    s_raw, s_done = sat_lit(r), sat_lit(d)
    print(f"SDR source: mean R,G,B difference (render - source) {dm[0]:+.1f} {dm[1]:+.1f} {dm[2]:+.1f} levels; "
          f"mean saturation source {s_raw:.3f}, render {s_done:.3f} ({100 * (s_done / s_raw - 1):+.1f}%)")
    imb = float(np.abs(dm - dm.mean()).max())
    print(f"channel balance: {imb:.2f} levels apart (limit 0.8)")
    if imb > 0.8 or np.abs(dm).max() > 3.0 or abs(s_done / s_raw - 1) > 0.025:
        sys.exit("FAIL: the head shots do not keep the source's colour (check the colour matrix and range in head.py)")
    print("OK: the head shots keep the source's natural colour")


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "check":
        check(sys.argv[2], final="--final" in sys.argv[3:])
