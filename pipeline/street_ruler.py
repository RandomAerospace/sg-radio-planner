## @file street_ruler.py
#  @brief Aim open street photos at a building and draw a blind ruler on it.
#
#  Used by verify_heights.py and check_patch.py. Photos come from KartaView.

"""Street-level height check: aim KartaView 360 photos (CC BY-SA) at a building and draw a blind ruler on it.
The reader sees tick numbers only, never the modelled height, so the reading is not led by the model."""
import concurrent.futures as cf, functools, io, json, math, pathlib, random, threading
import numpy as np, requests
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "data/cache/kartaview"; CACHE.mkdir(parents=True, exist_ok=True)
Image.MAX_IMAGE_PIXELS = None
TW, TH = 360, 470
CAM = 2.5  # camera height above road, m


def photos_near(lat, lon, radius=130):
    """! @brief 360 degree photos near a point, cached on disk.

    The service thins its answer to about a dozen photos a query, so ask on a lattice (see photos_in()) to see them all.
    @param lat Latitude.
    @param lon Longitude.
    @param radius Search radius in metres.
    @return List of photo records that have a heading."""
    f = CACHE / f"q_{lat:.4f}_{lon:.4f}{'' if radius >= 130 else f'_{radius}'}.json"
    if not f.exists():
        r = requests.get("https://api.kartaview.org/2.0/photo/", params=dict(lat=lat, lng=lon, radius=radius, itemsPerPage=100), timeout=40)
        d = r.json()["result"]["data"] or []
        q = f.with_suffix(f".{threading.get_ident()}"); q.write_text(json.dumps([{k: x[k] for k in ("id", "lat", "lng", "heading", "projection", "shotDate", "imageProcUrl")} for x in d])); q.replace(f)  # neighbours share a file
    return [x for x in json.loads(f.read_text()) if x["projection"] == "SPHERE" and x["heading"]]


def photos_in(box, to_ll, step=50):
    """! @brief Every 360 photo in an SVY21 box plus 170 m around it.
    @param box (e0, n0, e1, n1) in metres.
    @param to_ll Function from SVY21 to longitude and latitude.
    @param step Spacing of the questions in metres.
    @return List of photo records without duplicates."""
    pts = [to_ll(x, y)[::-1] for x in np.arange(box[0] - 170, box[2] + 171, step) for y in np.arange(box[1] - 170, box[3] + 171, step)]
    with cf.ThreadPoolExecutor(8) as ex: return list({p["id"]: p for L in ex.map(lambda q: photos_near(*q, 40), pts) for p in L}.values())


@functools.lru_cache(8)
def panorama(ph_id, url):
    """! @brief One panorama as a 6000 x 3000 image, cached on disk and in memory.
    @param ph_id Photo id.
    @param url Address of the image.
    @return RGB array."""
    f = CACHE / f"p_{ph_id}.jpg"
    if not f.exists():
        r = requests.get(url, timeout=60); r.raise_for_status()
        im = Image.open(io.BytesIO(r.content)); im.draft("RGB", (6500, 3250)); im = im.convert("RGB").resize((6000, 3000)); im.save(f, quality=88)
    return np.asarray(Image.open(f))


def pick_view(g, h, grids, to_svy, to_ll, most=5, per=1, photos=None):
    """! @brief Best photos and wall points for a footprint, best first.

    Roof below 33 degrees (the photos are masked near the zenith), nothing in the model hiding it, as few trees as possible.
    Tries the nearest wall point and the corners facing the camera.
    @param g Footprint in SVY21.
    @param h Modelled height in metres.
    @param grids Object with at(name, x, y), see verify_heights.Grids.
    @param to_svy Function from longitude and latitude to SVY21.
    @param to_ll Function from SVY21 to longitude and latitude.
    @param most Most views to return.
    @param per Wall points allowed per photo.
    @param photos Photo records, or None to ask around the building.
    @return List of (score, photo, camera, wall point, distance, camera height, wall ground height)."""
    c = g.representative_point(); lon, lat = to_ll(c.x, c.y); found = []
    shell = max(getattr(g, "geoms", [g]), key=lambda p: p.area).simplify(2).exterior
    for ph in photos if photos is not None else photos_near(lat, lon, 220):
        x, y = to_svy(float(ph["lng"]), float(ph["lat"])); cam = Point(x, y); near = g.distance(cam)
        if near < 12 or near > 170: continue
        zc = grids.at("dtm", x, y) + CAM; here = []
        for q in [nearest_points(g, cam)[0]] + ([Point(p) for p in shell.coords[:-1]] if per == 1 else [shell.interpolate(t) for t in np.arange(4, shell.length, 8)]):
            s = cam.distance(q)
            if s > near + 45 or s > 170 or LineString([cam, q]).intersection(shell).length > 1 or LineString([cam, q]).crosses(g.buffer(-1)): continue
            zq = grids.at("dtm", q.x, q.y); el = (zq + h - zc) / s
            if not 0.08 < el < 0.65: continue
            bad = trees = 0
            for t in np.arange(4, s - 5, 2.5):
                px, py = x + (q.x - x) * t / s, y + (q.y - y) * t / s; z = grids.at("dtm", px, py) - zc
                bad += z + grids.at("bld", px, py) > max(0.6 * el * t, 1); trees += z + grids.at("can", px, py) > 0.6 * el * t
            if bad: continue
            score = trees * 2 + s / 40 - 3 * min(el, 0.4)
            here.append((score, ph, (x, y), (q.x, q.y), s, zc, zq))
        here.sort(key=lambda b: b[0]); keep = []
        for b in here:  # `per` wall points a photo, at least 10 m apart: one may show between the trees
            if len(keep) < per and all(math.dist(b[3], k[3]) > 10 for k in keep): keep.append(b)
        found += keep
    return sorted(found, key=lambda b: b[0])[:most]


def roofline(im, X=TW // 2):
    """! @brief Free check before anyone pays to look at a photo.

    From the top down the ruler, is there smooth sky, then a sharp edge, then something that is not leaves? It decides
    whether a photo is usable, not the height.
    @param im Tile image.
    @param X Column of the ruler.
    @return Row of the edge, or None."""
    a = np.asarray(im).astype(float)[:, X - 14:X + 15]; col = np.median(a, 1); lum = col.mean(1); ok = np.flatnonzero(lum > 40)
    if len(ok) == 0: return None
    top = ok[0] + 6
    sky = a[top:top + 12]
    if len(sky) < 12 or sky.mean() < 125 or sky.mean(2).std() > 16 or np.median(2 * sky[..., 1] - sky[..., 0] - sky[..., 2]) > 14: return None
    for y in range(top + 12, TH - 60):
        if abs(np.median(lum[y - 5:y - 1]) - np.median(lum[y + 1:y + 5])) > 16 or np.abs(np.median(col[y - 5:y - 1], 0) - np.median(col[y + 1:y + 5], 0)).max() > 24:
            b = np.asarray(im).astype(float)[y + 4:y + 44, X - 25:X + 26]; green = 2 * b[..., 1] - b[..., 0] - b[..., 2]
            rough = np.abs(np.diff(b.mean(2), axis=1)).mean()
            return None if np.mean(green > 14) > 0.25 or rough > 17 or y - top < 14 else y
    return None


def tile(label, g, view, unit):
    """! @brief Straight-line view with a ruler on the nearest wall; one tick = `unit` metres above the building's ground.
    @param label Text in the corner.
    @param g Footprint in SVY21.
    @param view One view from pick_view().
    @param unit Metres per tick.
    @return Image; info["edge"] holds the roofline in ticks, or None."""
    _, ph, (x, y), (qx, qy), s, zc, zq = view; pano = panorama(ph["id"], ph["imageProcUrl"]); H, W = pano.shape[:2]
    az = math.atan2(qx - x, qy - y); top, bot = (zq + 10.6 * unit - zc) / s, (zq - 0.8 * unit - zc) / s
    top = min(top, 1.0); p0 = (math.atan(top) + math.atan(bot)) / 2
    half = max(math.atan(top) - p0, 0.12); f = TH / 2 / math.tan(half)
    u, v = np.meshgrid((np.arange(TW) - TW / 2) / f, (TH / 2 - np.arange(TH)) / f)
    fwd, up = math.cos(p0) - v * math.sin(p0), math.sin(p0) + v * math.cos(p0)
    A = az + np.arctan2(u, fwd) - math.radians(float(ph["heading"])); E = np.arctan2(up, np.hypot(u, fwd))
    im = Image.fromarray(pano[np.clip(((0.5 - E / math.pi) * H).astype(int), 0, H - 1), (((A / (2 * math.pi)) + 0.5) * W).astype(int) % W])
    edge = roofline(im); d = ImageDraw.Draw(im); font = ImageFont.truetype("arial.ttf", 15); big = ImageFont.truetype("arialbd.ttf", 22)
    row = lambda z: TH / 2 - f * math.tan(math.atan((z - zc) / s) - p0)
    X = TW / 2; d.line([(X, row(zq)), (X, row(min(zq + 10 * unit, zc + s)))], fill="#ff2bd6", width=2)
    for k in range(11):
        if (zq + k * unit - zc) / s > 1.0: break
        yy = row(zq + k * unit); d.line([(X - 9, yy), (X + 9, yy)], fill="#ff2bd6", width=2); d.text((X + 13, yy - 9), str(k), fill="#fff", font=font, stroke_width=2, stroke_fill="#000")
    for bx, by in g.minimum_rotated_rectangle.exterior.coords[:4]:  # which building: ticks along the bottom at its corners
        a = math.atan2(bx - x, by - y) - az; a = (a + math.pi) % (2 * math.pi) - math.pi
        if abs(a) < 1.2: cx = TW / 2 + f * math.tan(a) * math.cos(p0); d.polygon([(cx - 6, TH), (cx + 6, TH), (cx, TH - 12)], fill="#ffe100")
    d.rectangle([0, 0, 44, 28], fill="#000"); d.text((6, 1), label, fill="#fff", font=big)
    im.info["edge"] = None if edge is None else (zc + s * math.tan(p0 + math.atan((TH / 2 - edge) / f)) - zq) / unit
    return im


def sheets(items, out, per=8, seed=0):
    """! @brief Write contact sheets and key.json.
    @param items Dicts with key, g, view, h and stratum.
    @param out Output folder.
    @param per Tiles per sheet.
    @param seed Seed of the random ruler scales.
    @return Sheet paths."""
    out.mkdir(parents=True, exist_ok=True); rng = random.Random(seed); key, tiles = {}, []
    def one(a):
        """! @brief Tile of one item, or None when its photo cannot be read."""
        i, it = a; unit = it["h"] * it["scale"] / 10
        try: return i, unit, it.get("tile") or tile(str(i + 1), it["g"], it["view"], unit)
        except (requests.RequestException, OSError) as e: return i, unit, None
    for i, it in enumerate(items):
        it.setdefault("scale", rng.uniform(1.25, 2.3))
        if it.get("tile"): d = ImageDraw.Draw(it["tile"]); d.rectangle([0, 0, 44, 28], fill="#000"); d.text((6, 1), str(i + 1), fill="#fff", font=ImageFont.truetype("arialbd.ttf", 22))
    with cf.ThreadPoolExecutor(4) as ex:
        for i, unit, im in ex.map(one, enumerate(items)):
            if im is not None: tiles.append(im); key[str(i + 1)] = {"id": items[i]["key"], "unit": unit, "model": items[i]["h"], "dist": round(items[i]["view"][4], 1), "stratum": items[i]["stratum"], "photo": items[i]["view"][1]["id"], "edge": im.info.get("edge")}
    paths = []
    for n in range(0, len(tiles), per):
        im = Image.new("RGB", (TW * 4, TH * 2))
        for j, t in enumerate(tiles[n:n + per]): im.paste(t, (j % 4 * TW, j // 4 * TH))
        p = out / f"sheet{n // per + 1}.jpg"; im.save(p, quality=85); paths.append(p)
    json.dump(key, open(out / "key.json", "w"), indent=0)
    return paths
