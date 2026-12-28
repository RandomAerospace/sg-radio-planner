## @file tiles.py
#  @brief Write Mapbox Vector Tiles 2.1 without extra packages.
#
#  Shapes go in as Web Mercator polygons. Files come out as z/x/y.pbf.

"""Vector tiles (Mapbox Vector Tile 2.1) without extra packages: shapes in, {z}/{x}/{y}.pbf out."""
import collections, struct
import numpy as np, shapely

R = 20037508.342789244


def varints(a):
    """! @brief Protobuf varints of an array of integers below 2^35, as bytes.
    @param a Array of integers, not negative.
    @return Bytes."""
    a = np.asarray(a, "u8"); s = np.arange(5, dtype="u8") * 7; p = (a[:, None] >> s) & 127
    n = 1 + sum((a >= (1 << (7 * k))).astype(int) for k in range(1, 5)); col = np.arange(5); p |= (col < n[:, None] - 1).astype("u8") << 7
    return p[col < n[:, None]].astype("u1").tobytes()


def vi(n):
    """! @brief Protobuf varint of one integer.
    @param n Integer, not negative.
    @return Bytes."""
    out = bytearray()
    while n > 127: out.append(n & 127 | 128); n >>= 7
    out.append(n); return bytes(out)


## @brief Length-delimited protobuf field.
#  @param k Field number.
#  @param b Content.
#  @return Bytes.
def field(k, b): return vi(k << 3 | 2) + vi(len(b)) + b
## @brief Vector tile value: text, float or integer.
#  @param v The value.
#  @return Bytes.
def value(v): return field(1, v.encode()) if isinstance(v, str) else vi(3 << 3 | 1) + struct.pack("<d", v) if isinstance(v, float) else vi(5 << 3) + vi(v)


def polygon(g, x0, y1, scale):
    """! @brief Geometry commands of a (multi)polygon; empty when it collapses to nothing at this scale.
    @param g Polygon or MultiPolygon in Web Mercator metres.
    @param x0 West edge of the tile.
    @param y1 North edge of the tile.
    @param scale Tile units per metre.
    @return Bytes."""
    out, cur = [], np.zeros(2, "i8")
    for p in shapely.get_parts(g):
        if p.geom_type != "Polygon": continue
        for k, ring in enumerate(shapely.get_rings(p)):
            c = shapely.get_coordinates(ring); q = np.column_stack([np.rint((c[:, 0] - x0) * scale), np.rint((y1 - c[:, 1]) * scale)]).astype("i8")[:-1]
            q = q[np.r_[True, (q[1:] != q[:-1]).any(1)]]
            if len(q) > 1 and (q[0] == q[-1]).all(): q = q[:-1]
            n = np.roll(q, -1, 0); area = int((q[:, 0] * n[:, 1] - n[:, 0] * q[:, 1]).sum())
            if len(q) < 3 or area == 0:
                if k == 0: break
                continue
            if (area > 0) != (k == 0): q = q[::-1]  # outer rings positive, holes negative, with y pointing down
            d = np.diff(np.vstack([cur, q]), axis=0); cur = q[-1]; d = (d << 1) ^ (d >> 63)
            out += [np.array([9]), d[0], np.array([(len(q) - 1) << 3 | 2]), d[1:].ravel(), np.array([15])]
    return varints(np.concatenate(out)) if out else b""


def layer(name, feats, extent):
    """! @brief One vector tile layer.
    @param name Layer name.
    @param feats List of (id or None, geometry bytes, properties).
    @param extent Tile units along one side.
    @return Bytes."""
    keys, vals, body = {}, {}, []
    for i, g, p in feats:
        t = [n for k, v in p.items() for n in (keys.setdefault(k, len(keys)), vals.setdefault((type(v), v), len(vals)))]
        body.append(field(2, (b"" if i is None else vi(1 << 3) + vi(i)) + (field(2, varints(t)) if t else b"") + vi(3 << 3) + vi(3) + field(4, g)))
    return field(3, vi(15 << 3) + vi(2) + field(1, name.encode()) + b"".join(body) + b"".join(field(3, k.encode()) for k in keys) + b"".join(field(4, value(v)) for _, v in vals) + vi(5 << 3) + vi(extent))


def cut(name, z, geoms, ids, props, extent=4096, buffer=1 / 64, only=None):
    """! @brief Cut Web Mercator polygons into the tiles of one zoom.
    @param name Layer name.
    @param z Zoom level.
    @param geoms Array of polygons.
    @param ids Feature ids, or None.
    @param props Properties, one dict per polygon.
    @param extent Tile units along one side.
    @param buffer Overlap round a tile as a share of its size.
    @param only Function (x, y) that says whether to make a tile, or None for all.
    @return Dict from (x, y) to layer bytes."""
    size = 2 * R / 2**z; b = shapely.bounds(geoms); pad = size * buffer; out = collections.defaultdict(list)
    X0, X1 = (np.floor((b[:, k] + s + R) / size).astype(int) for k, s in ((0, -pad), (2, pad))); Y0, Y1 = (np.floor((R - b[:, k] + s) / size).astype(int) for k, s in ((3, -pad), (1, pad)))
    todo = collections.defaultdict(list)
    for i in range(len(geoms)):
        for x in range(X0[i], X1[i] + 1):
            for y in range(Y0[i], Y1[i] + 1): todo[x, y].append(i)
    for (x, y), L in todo.items():
        if only and not only(x, y): continue
        x0, y1 = x * size - R, R - y * size; box = shapely.box(x0 - pad, y1 - size - pad, x0 + size + pad, y1 + pad)
        L = np.array(L); G = geoms[L]; k = ~((b[L, 0] >= x0 - pad) & (b[L, 2] <= x0 + size + pad) & (b[L, 1] >= y1 - size - pad) & (b[L, 3] <= y1 + pad))
        if k.any(): G = G.copy(); shapely.prepare(box); G[k] = shapely.intersection(G[k], box)
        f = [(None if ids is None else int(ids[i]), q, props[i]) for i, g in zip(L, G) if (q := polygon(g, x0, y1, extent / size))]
        if f: out[x, y] = layer(name, f, extent)
    return out


def write(folder, z, *layers):
    """! @brief Write the layers of one zoom to disk.
    @param folder Tile folder.
    @param z Zoom level.
    @param layers Dicts from (x, y) to layer bytes.
    @return Dict with tile count, bytes and largest tile."""
    n = []
    for k in set().union(*layers):
        d = folder / str(z) / str(k[0]); d.mkdir(parents=True, exist_ok=True); b = b"".join(q.get(k, b"") for q in layers); (d / f"{k[1]}.pbf").write_bytes(b); n.append(len(b))
    return {"tiles": len(n), "bytes": sum(n), "largest": max(n, default=0)}
