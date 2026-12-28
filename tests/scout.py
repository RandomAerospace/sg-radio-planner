"""Unit tests for RayScene._scout compact-index filtering (no GPU or server)."""
import pathlib, sys, types
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from raytrace import RayScene


def pick_scouts(free, ny, nx, g):
    by, bx = -(-ny // g), -(-nx // g)
    luck = np.zeros((by * g, bx * g), "f4")
    luck[:ny, :nx] = np.random.default_rng(1).random((ny, nx), "f4") * free.reshape(ny, nx)
    luck = luck.reshape(by, g, bx, g).swapaxes(1, 2).reshape(by * bx, -1)
    k = luck.argmax(1)
    used = luck[np.arange(len(k)), k] > 0
    b = np.flatnonzero(used)
    r, c = b // bx * g + k[b] // g, b % bx * g + k[b] % g
    return r * nx + c, used, by, bx


def original_scout_blocks(found, look, lit, used, by, bx, ny, nx, g, share):
    """Reference implementation matching the pre-optimization full-grid _scout logic."""
    if not found or not len(look):
        return np.zeros(0, "i8"), np.zeros(0, "i8")
    e, q, v = (np.concatenate(a) for a in zip(*found))
    q = look[q]
    tot = np.bincount(q, v, ny * nx) + lit
    big = v > share * tot[q]
    with np.errstate(divide="ignore", invalid="ignore"):
        frac = (v / tot[q])[big]
    e, q, v = e[big].astype("i8"), q[big].astype("i8"), frac
    o = np.argsort(-v)
    e, r, c = e[o], q[o] // nx // g, q[o] % nx // g
    d = np.array([(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)])
    r, c = (r + d[:, :1]).ravel(), (c + d[:, 1:]).ravel()
    ok = (r >= 0) & (r < by) & (c >= 0) & (c < bx)
    ok[ok] &= used[r[ok] * bx + c[ok]]
    key = (np.tile(e, 9) * (by * bx) + r * bx + c)[ok]
    _, first = np.unique(key, return_index=True)
    key = key[np.sort(first)]
    return key // (by * bx), key % (by * bx)


def assert_same(got, exp, label):
    assert len(got) == 2 and len(exp) == 2, label
    for a, b, name in ((got[0], exp[0], "edges"), (got[1], exp[1], "blocks")):
        assert a.dtype == b.dtype == np.int64, f"{label} {name} dtype {a.dtype} != {b.dtype}"
        assert np.array_equal(a, b), f"{label} {name} mismatch:\n  got={a}\n  exp={b}"


def test_empty_cases():
    ny, nx, g = 13, 17, 4
    free = np.ones(ny * nx, bool)
    lit = np.full(ny * nx, 0.25, "f4")
    look, used, by, bx = pick_scouts(free, ny, nx, g)

    # No chunks appended
    got = RayScene._scout_blocks([], look, lit, used, by, bx, nx, g, 0.1)
    exp = original_scout_blocks([], look, lit, used, by, bx, ny, nx, g, 0.1)
    assert_same(got, exp, "empty-found")
    assert len(got[0]) == 0

    # Empty arrays inside found
    empty_chunk = [(np.zeros(0, "u4"), np.zeros(0, "u4"), np.zeros(0, "f4"))]
    got = RayScene._scout_blocks(empty_chunk, look, lit, used, by, bx, nx, g, 0.1)
    exp = original_scout_blocks(empty_chunk, look, lit, used, by, bx, ny, nx, g, 0.1)
    assert_same(got, exp, "empty-chunks")
    assert len(got[0]) == 0

    # No free cells -> empty look
    no_free = np.zeros(ny * nx, bool)
    look0, used0, by0, bx0 = pick_scouts(no_free, ny, nx, g)
    got = RayScene._scout_blocks([], look0, lit, used0, by0, bx0, nx, g, 0.1)
    exp = original_scout_blocks([], look0, lit, used0, by0, bx0, ny, nx, g, 0.1)
    assert_same(got, exp, "no-free")
    assert len(got[0]) == 0

    # All hits filtered out (including zero-power hits with zero lit)
    lit0 = np.zeros(ny * nx, "f4")
    weak = [(np.array([0, 1], "u4"), np.array([0, 1], "u4"), np.array([0.0, 0.0], "f4"))]
    got = RayScene._scout_blocks(weak, look, lit0, used, by, bx, nx, g, 0.1)
    exp = original_scout_blocks(weak, look, lit0, used, by, bx, ny, nx, g, 0.1)
    assert_same(got, exp, "zero-power")
    assert len(got[0]) == 0


def test_repeated_hits_and_dedup():
    ny, nx, g = 15, 19, 4
    free = np.ones((ny, nx), bool)
    free[4:8, 4:8] = False  # leave one interior block completely unused
    free = free.ravel()
    look, used, by, bx = pick_scouts(free, ny, nx, g)
    lit = np.linspace(0.0, 0.5, ny * nx, dtype="f4")

    # Multiple chunks, repeated (e, q) hits, multiple edges on the same scout point,
    # and same edge hitting neighbouring scout points.
    n = len(look)
    c1 = (
        np.array([2, 2, 5, 1, 5], "u4"),
        np.array([0, 0, 0, 1, 1], "u4"),
        np.array([0.4, 0.3, 0.2, 1.0, 0.15], "f4"),
    )
    c2 = (
        np.array([2, 7, 5, 7], "u4"),
        np.array([min(2, n - 1), 0, min(3, n - 1), min(2, n - 1)], "u4"),
        np.array([0.5, 0.05, 0.9, 0.5], "f4"),
    )
    found = [c1, c2]
    for share in (0.03, 0.1, 0.35):
        got = RayScene._scout_blocks(found, look, lit, used, by, bx, nx, g, share)
        exp = original_scout_blocks(found, look, lit, used, by, bx, ny, nx, g, share)
        assert_same(got, exp, f"repeated-share-{share}")


def test_ties_and_boundary():
    ny, nx, g = 12, 12, 4
    free = np.ones(ny * nx, bool)
    look, used, by, bx = pick_scouts(free, ny, nx, g)
    lit = np.zeros(ny * nx, "f4")

    # Exact ties in v / tot[q] across different edges and blocks, plus exact boundary v == share * tot[q]
    found = [
        (
            np.array([4, 1, 3, 2, 0, 5, 6], "u4"),
            np.array([0, 0, 1, 1, 2, 3, 3], "u4"),
            np.array([0.5, 0.5, 0.5, 0.5, 1.0, 0.25, 0.75], "f4"),
        )
    ]
    # At q=3: tot=1.0, v=0.25 -> v > 0.25 * 1.0 is False (exact power-of-two boundary)
    got = RayScene._scout_blocks(found, look, lit, used, by, bx, nx, g, 0.25)
    exp = original_scout_blocks(found, look, lit, used, by, bx, ny, nx, g, 0.25)
    assert_same(got, exp, "ties-and-boundary")
    assert 5 not in got[0], "exact boundary v == share * tot must be excluded"
    # Also check non-exact float32 rounding boundary (0.1f + 0.9f vs share=0.1)
    found_f32 = [(np.array([5, 6], "u4"), np.array([3, 3], "u4"), np.array([0.1, 0.9], "f4"))]
    assert_same(
        RayScene._scout_blocks(found_f32, look, lit, used, by, bx, nx, g, 0.1),
        original_scout_blocks(found_f32, look, lit, used, by, bx, ny, nx, g, 0.1),
        "ties-f32-rounding",
    )


def test_random_equivalence():
    rng = np.random.default_rng(42)
    for case in range(40):
        g = int(rng.choice([2, 4, 8]))
        ny = int(rng.integers(3, 35))
        nx = int(rng.integers(3, 35))
        free = rng.random(ny * nx) > rng.uniform(0.0, 0.5)
        look, used, by, bx = pick_scouts(free, ny, nx, g)
        lit = (rng.random(ny * nx) * rng.choice([0.0, 0.1, 2.0])).astype("f4")
        n = len(look)
        n_chunks = int(rng.integers(0, 5))
        found = []
        if n > 0:
            for _ in range(n_chunks):
                k = int(rng.integers(0, 40))
                e = rng.integers(0, 15, size=k, dtype="u4")
                q = rng.integers(0, n, size=k, dtype="u4")
                # Include discrete values to provoke ties
                v = rng.choice(np.array([0.0, 0.05, 0.1, 0.25, 0.5, 1.0], "f4"), size=k)
                found.append((e, q, v))
        share = float(rng.choice([0.03, 0.1, 0.25]))
        got = RayScene._scout_blocks(found, look, lit, used, by, bx, nx, g, share)
        exp = original_scout_blocks(found, look, lit, used, by, bx, ny, nx, g, share)
        assert_same(got, exp, f"fuzz-{case}")


def test_scout_method_no_gpu():
    """Exercise RayScene._scout end-to-end with tiny CPU stubs for drjit and mitsuba."""
    dr = types.ModuleType("drjit")
    mi = types.ModuleType("mitsuba")
    mi.UInt = lambda x: np.asarray(x, dtype=np.uint32)
    mi.Float = lambda x: np.asarray(x, dtype=np.float32)
    mi.Bool = lambda x: np.asarray(x, dtype=bool)
    mi.Point3f = object
    dr.gather = lambda _t, arr, idx: arr[idx]
    dr.eval = lambda *_a: None
    dr.arange = lambda _t, n: np.arange(n, dtype=np.uint32)
    dr.opaque = lambda _t, x: np.uint32(x)
    dr.repeat = lambda a, k: np.repeat(a, k)
    dr.tile = lambda a, k: np.tile(a, k)

    saved = {k: sys.modules.get(k) for k in ("drjit", "mitsuba")}
    sys.modules["drjit"], sys.modules["mitsuba"] = dr, mi
    try:
        scene = RayScene.__new__(RayScene)
        ny, nx, g, m = 14, 18, 4, 9
        free = np.ones(ny * nx, bool)
        free[:10] = False
        lit = np.linspace(0.0, 0.2, ny * nx, dtype="f4")
        Pn = np.arange(ny * nx, dtype="f4")
        look, used, by, bx = pick_scouts(free, ny, nx, g)
        rng = np.random.default_rng(7)
        # Pre-generate deterministic hits per (edge, scout_idx)
        recorded = []

        def fake_add(iw, ip, _ok, found, _near):
            mask = rng.random(len(iw)) < 0.25
            e_hit, q_hit = iw[mask], ip[mask]
            v_hit = rng.choice(np.array([0.05, 0.2, 0.2, 0.8], "f4"), size=len(e_hit))
            chunk = [e_hit, q_hit, v_hit]
            found.append(chunk)
            recorded.append(chunk)

        got = scene._scout(fake_add, Pn, free, lit, m, ny, nx, g, batch=30, share=0.1)
        exp = original_scout_blocks(recorded, look, lit, used, by, bx, ny, nx, g, 0.1)
        assert_same(got, exp, "scout-e2e")

        # Empty free mask through _scout
        got0 = scene._scout(fake_add, Pn, np.zeros(ny * nx, bool), lit, m, ny, nx, g, batch=30, share=0.1)
        assert_same(got0, (np.zeros(0, "i8"), np.zeros(0, "i8")), "scout-e2e-empty")
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


if __name__ == "__main__":
    test_empty_cases()
    test_repeated_hits_and_dedup()
    test_ties_and_boundary()
    test_random_equivalence()
    test_scout_method_no_gpu()
    print("scout tests: OK")
