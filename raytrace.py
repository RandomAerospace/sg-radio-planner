"""GPU ray tracing with NVIDIA Sionna RT over the generated region mesh.

Terrain only blocks (it has no reflection): Sionna radio maps add ray powers without phase, so the ground-reflected
ray would add 3 dB where real low antennas lose tens of dB. The app adds that ground-proximity loss, foliage and
building entry loss from the path-profile engine instead.

What is changed against stock Sionna RT, and why: docs/sionna-modifications.md.
@see sionna_modifications"""
import gc, json, pathlib, threading, time
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
RE = 8.495e6  # m, 4/3 of the earth's radius, as in the path profile (engine.js)
GPU = threading.RLock()  # one user of the graphics card at a time, for every scene
TERRAIN = {1: 20, 2: 40}  # m, cells of the ground that blocks rays, by step
MARGIN = 200  # m of buildings kept round a window, because they can reflect back into it


# Bent paths: look at one point in a block of SCOUT x SCOUT cells first; an edge counts there if it gives SHARE of the power. Edges within LEAST metres
# always count (quick, dense). Skip what cannot reach SKIP of the power already found. Below FEW edge-point pairs nothing is left out.
SCOUT, SHARE, LEAST, SKIP, FEW = (8, 4), (0.1, 0.03), (400, 800), 0.01, 4e9
DENSE = 4e8  # rays from which a map counts as dense


def pattern_loss(ant, d, dr=np):
    """dB below the peak of an antenna in direction d (unit vectors east, north, up). ITU-R F.1336-5 peak side lobes. Works on numpy and Dr.Jit

    @param ant dict: kind "omni" or "beam", d peak gain in dBi, tilt in degrees up, az in degrees from north (beams), optional f in MHz (omni side
               lobes) and optional lean, the tilt of the local ground against the scene axes (see RayScene._up)
    @param d   three arrays: the direction in which the wave leaves the antenna
    @param dr  the array library to compute with: numpy or drjit
    @return loss in dB, 0 or more
    @see sionna_modifications"""
    if "lean" in ant: a, b = ant["lean"]; d = (d[0] - d[2] * a, d[1] - d[2] * b, d[2] + d[0] * a + d[1] * b)
    G = ant["d"]; log, where, asin = (np.log10, np.where, np.arcsin) if dr is np else ((lambda x: dr.log(x) / np.log(10)), dr.select, dr.safe_asin)
    if ant["kind"] == "omni":
        t3 = 107.6 * 10 ** (-0.1 * G); k = 0.7 if ant.get("f", 0) < 3000 else 0.0; t4 = t3 * (1 - np.log10(k + 1) / 1.2) ** 0.5; e = abs(asin(d[2]) * (180 / np.pi) - ant["tilt"]); x = dr.maximum(e, 1e-3) / t3
        return where(e < t4, 12 * x * x, where(e < t3, 12 - 10 * np.log10(k + 1), 12 - 10 * log(1 / (x * dr.sqrt(x)) + k)))
    a, t = np.radians(ant["az"]), np.radians(ant["tilt"]); c = d[0] * float(np.sin(a) * np.cos(t)) + d[1] * float(np.cos(a) * np.cos(t)) + d[2] * float(np.sin(t))
    p = 90 - asin(dr.clip(c, -1, 1)) * (180 / np.pi); p3 = (27000 * 10 ** (-0.1 * G)) ** 0.5; p1 = 1.9 * p3; p2 = max(p1, p1 * 10 ** ((G - 6) / 32)); x = p / p3
    return dr.maximum(where(p < 1.08 * p3, 12 * x * x, where(p < p1, 14.0, where(p < p2, 14 + 32 * log(dr.maximum(p, 1e-3) / p1), G + 8.0))), 0)


Z0 = 0.01  # how tightly rays are aimed at the horizon: density falls off as 1 / (|sin elevation| + Z0)


def aimed_rays(n, origins, ant=None):
    """n rays from one point on a Fibonacci spiral that is dense near the horizon, where all the distant walls are, and the solid
    angle each ray stands for, times the antenna pattern. Sionna's own launch is even, so most rays go to the sky and the nearest streets.

    Takes the place of spawn_ray_from_sources in the patched solver (_load_solver). For one transmitter only.
    @param n       number of rays
    @param origins position of the transmitter, a Point3f of width 1
    @param ant     antenna as in pattern_loss, or None for the same power in every direction
    @return (rays, weight of each ray in steradians: solid angle times linear antenna gain below the peak)
    @see sionna_modifications"""
    import drjit as dr, mitsuba as mi
    from sionna.rt.utils import fibonacci_lattice
    u = fibonacci_lattice(n); t = 2 * u.y - 1; q = float(np.log((1 + Z0) / Z0))
    z = dr.minimum(Z0 * (dr.exp(q * dr.abs(t)) - 1), 1); r = dr.safe_sqrt(1 - z * z); s, c = dr.sincos(dr.two_pi * u.x)
    ray = mi.Ray3f(o=dr.repeat(origins, n), d=mi.Vector3f(r * c, r * s, dr.copysign(z, t))); ray.time = dr.zeros(mi.Float, n)
    sr = 4 * dr.pi / n * q * (z + Z0)
    return ray, sr if ant is None else sr * dr.power(10, -0.1 * pattern_loss(ant, ray.d, dr))


def wedge_field(f_mhz, d, n0, nn, a, b, s1, s2, stock=False):
    """Field bent round a building edge, for a source that gives exp(-jkr)/r in the open, without the phase of the way there.
    d edge direction, n0 and nn outward normals of its faces, a and b vectors from the edge to the two ends. UTD with the finite
    conductivity form of Luebbers (1984), D = d1 + d2 + R0 d4 + Rn d3, waves polarised upright. Sionna 2.2.1 uses R0 (d1 - d4) + d2 - d3
    (stock=True) while the source is less than 90 degrees from face 0 of a square corner. It was seen 2 to 6 dB too strong in shadow for low stations;
    at other angles it is too weak.

    @param f_mhz frequency in MHz
    @param d     unit direction of the edge
    @param n0    outward normal of the face turned toward the source
    @param nn    outward normal of the other face
    @param a     vector from the bend point to the source
    @param b     vector from the bend point to the receiver
    @param s1    length of the way from the source to the edge, m
    @param s2    length of the way from the edge to the receiver, m
    @param stock True: the form Sionna 2.2.1 uses, needed only to divide it out again (RayScene._bend_fix)
    @return complex field, one per element. Free space would give 1 / r
    @see sionna_modifications"""
    import drjit as dr, mitsuba as mi
    from sionna.rt.utils import cot_times_f_utd, itu_coefficients_single_layer_slab
    k = 2 * np.pi * f_mhz / 299.79; g = f_mhz / 1000; eta = mi.Complex2f(5.24, -17.98 * 0.0462 * g ** 0.7822 / g); face = dr.cross(n0, d)
    ## Angle of vector u round the edge, from face 0 through the open air, 0 to 2 pi
    def turn(u): x = dr.atan2(dr.dot(u, n0), dr.dot(u, face)); return dr.select(x < 0, x + dr.two_pi, x)
    n = 2 - dr.safe_acos(-dr.dot(n0, nn)) / dr.pi; p0, ph = dr.minimum(turn(a), n * dr.pi), dr.minimum(turn(b), n * dr.pi); sb = dr.safe_sqrt(1 - dr.square(dr.dot(a, d) / s1)); kl = k * s1 * s2 / (s1 + s2) * sb * sb
    ## One of the four terms: cotangent times transition function. beta: difference or sum of the two angles
    def term(beta, sign): N = dr.round((beta + sign * dr.pi) / (dr.two_pi * n)); return cot_times_f_utd((dr.pi + sign * beta) / (2 * n), kl * 2 * dr.square(dr.cos(n * dr.pi * N - beta / 2)), n, kl)
    ## Reflection coefficient of a 0.25 m concrete slab at this angle from the face. Edges steeper than |d.z| = 0.7 count as upright (field along the edge), others as level
    def wall(angle): te, tm, _, _ = itu_coefficients_single_layer_slab(dr.maximum(sb * dr.sin(angle), 1e-4), eta, mi.Float(0.25), mi.Float(299.79 / f_mhz)); up = dr.abs(d.z) > 0.7; return mi.Complex2f(dr.select(up, te.real, tm.real), dr.select(up, te.imag, tm.imag))
    d1, d2, d3, d4 = term(ph - p0, 1), term(ph - p0, -1), term(ph + p0, 1), term(ph + p0, -1); R0 = wall(p0)
    D = R0 * (d1 - d4) + d2 - d3 if stock else d1 + d2 + R0 * d4 + wall(n * dr.pi - ph) * d3
    return D * mi.Complex2f(-(0.5 ** 0.5), 0.5 ** 0.5) / (2 * n * float(np.sqrt(2 * np.pi * k)) * sb * dr.sqrt(s1 * s2 * (s1 + s2)))


def _load_solver():
    """RadioMapSolver that launches aimed rays. Used for reflections only: direct and bent paths are solved exactly (RayScene.exact)

    Reads the installed radio_map_solver.py, changes two statements, writes the result to data/rt/_radio_map_solver_patched.py and loads that copy as
    a module of its own. The installed package is not touched.
    @return the patched RadioMapSolver class. Set `ant` on the instance before each call
    @exception RuntimeError if either statement is not found exactly once, so another Sionna version cannot be patched by mistake
    @see sionna_modifications"""
    import importlib.util, sys
    import sionna.rt  # noqa: F401  (parent package must be loaded first)
    path = importlib.util.find_spec("sionna.rt.radio_map_solvers.radio_map_solver").origin
    src = pathlib.Path(path).read_text(encoding="utf-8")
    for old, new in (("""ray = spawn_ray_from_sources(fibonacci_lattice, samples_per_tx,
                                     tx_positions)""", "ray, solid_angle = AIM(samples_per_tx, tx_positions, self.ant)"),
                     ("""solid_angle = dr.full(mi.Float, 4.0 * dr.pi * dr.rcp(samples_per_tx),
                              num_samples)""", "")):
        if src.count(old) != 1: raise RuntimeError("Sionna RT has changed: check the patches in raytrace.py")
        src = src.replace(old, new)
    fixed = ROOT / "data/rt/_radio_map_solver_patched.py"  # on disk because Dr.Jit re-reads the source it compiles
    fixed.parent.mkdir(parents=True, exist_ok=True); fixed.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("sionna.rt.radio_map_solvers.radio_map_solver_patched", fixed)
    mod = importlib.util.module_from_spec(spec); sys.modules[spec.name] = mod; spec.loader.exec_module(mod); mod.AIM = aimed_rays
    return mod.RadioMapSolver


def find_edges(v, f):
    """Every convex building edge between two faces (roof lines and wall corners): start, direction, length, both face normals, one face.
    Face 0 of the direction convention: n0 x direction points into face 0.

    @param v vertices, n x 3, m
    @param f triangles, m x 3 vertex numbers, wound so that normals point outward
    @return (edges as n x 13 float32: start 3, direction 3, length 1, normal of face 0 3, normal of the other face 3; triangle number of face 0)
    @see sionna_modifications"""
    v, f = v.astype("f8"), f.astype("i8"); T = v[f]; N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); area = np.linalg.norm(N, axis=1); N /= np.maximum(area, 1e-12)[:, None]; mid = T.mean(1)
    e = np.stack([f, np.roll(f, -1, 1)], -1).reshape(-1, 2); e.sort(1); face = np.repeat(np.arange(len(f)), 3); k = e[:, 0] * len(v) + e[:, 1]; o = np.argsort(k, kind="stable"); same = np.flatnonzero(k[o][1:] == k[o][:-1])
    a, b, e = face[o[same]], face[o[same + 1]], e[o[same]]; p, d = v[e[:, 0]], v[e[:, 1]] - v[e[:, 0]]; L = np.linalg.norm(d, axis=1)
    keep = (L > 0.3) & (area[a] > 0) & (area[b] > 0) & (np.einsum("ij,ij->i", N[a], mid[b] - p) < -0.02) & (np.einsum("ij,ij->i", N[a], N[b]) < 0.985)
    a, b, p, d, L = a[keep], b[keep], p[keep], d[keep], L[keep]; d /= L[:, None]
    flip = np.einsum("ij,ij->i", np.cross(N[a], d), mid[a] - p) < 0; p = np.where(flip[:, None], p + d * L[:, None], p); d = np.where(flip[:, None], -d, d)
    return np.concatenate([p, d, L[:, None], N[a], N[b]], 1).astype("f4"), a.astype("u4")


class Buildings:
    """All buildings of a region and their edges, held once in memory. Finding edges is slow, so they are kept on disk too.

    Members: v and f vertices and triangles; vs, fs and es first vertex, triangle and edge of each building; box its rectangle; E and ef edges and
    their face 0 as find_edges gives them."""
    ## Loaded regions by folder
    held = {}

    def __new__(cls, region):
        """The one instance of a region. It is loaded again when buildings.npz has changed

        @param region name of the region, a folder under data/rt
        @return the shared Buildings object"""
        d = ROOT / "data/rt" / region; key = str(d); stamp = (d / "buildings.npz").stat().st_mtime_ns
        with GPU:
            if key not in cls.held or cls.held[key].stamp != stamp:
                b = super().__new__(cls)
                b._load(d, stamp)
                cls.held[key] = b
            return cls.held[key]

    def _load(self, d, stamp):
        """Read buildings.npz, and the edges from edges.npz if that belongs to it, or else find and store them

        @param d     folder of the region
        @param stamp modification time of buildings.npz, ns"""
        self.stamp = stamp
        with np.load(d / "buildings.npz") as z:
            self.v, self.f = z["v"].astype("f4"), z["f"].astype("u4"); one = "vs" not in z  # small test scenes have no list of buildings
            self.vs, self.fs, self.box = (np.array([0, len(self.v)]), np.array([0, len(self.f)]), np.r_[self.v[:, :2].min(0), self.v[:, :2].max(0)][None]) if one else (z["vs"].astype("i8"), z["fs"].astype("i8"), z["box"])
        cache = d / "edges.npz"
        if cache.exists():
            with np.load(cache) as z:
                if int(z["stamp"]) == stamp: self.E, self.ef, self.es = z["E"], z["ef"], z["es"]; return
        E, F, n = [], [], len(self.fs) - 1; i = 0
        while i < n:  # about half a million faces at a time
            j = max(i + 1, int(np.searchsorted(self.fs, self.fs[i] + 500000, "right")) - 1); a, f = find_edges(self.v[self.vs[i]:self.vs[j]], self.f[self.fs[i]:self.fs[j]] - self.vs[i]); f = f + self.fs[i]; o = np.argsort(f, kind="stable"); E.append(a[o]); F.append(f[o]); i = j
        self.E, self.ef = np.concatenate(E), np.concatenate(F); self.es = np.searchsorted(self.ef, self.fs)
        part = d / f"edges.{threading.get_ident()}.npz"; np.savez(part, E=self.E, ef=self.ef, es=self.es, stamp=stamp); part.replace(cache)

    def near(self, x0, y0, x1, y1):
        """Vertices, faces, edges and the face of each edge, for the buildings that touch a rectangle

        @param x0 west side, m from the region's south-west corner
        @param y0 south side
        @param x1 east side
        @param y1 north side
        @return (vertices, triangles, edges, triangle number of face 0 of each edge), numbered from 0 within the selection"""
        b = np.flatnonzero((self.box[:, 2] >= x0) & (self.box[:, 0] <= x1) & (self.box[:, 3] >= y0) & (self.box[:, 1] <= y1))
        ## Numbers of all items of the chosen buildings, the first new number of each building, and how many it has
        def take(s): n = s[b + 1] - s[b]; first = np.cumsum(n) - n; return np.repeat(s[b] - first, n) + np.arange(n.sum()), first, n
        (iv, v0, _), (jf, f0, nf), (ie, _, ne) = take(self.vs), take(self.fs), take(self.es)
        return self.v[iv], (self.f[jf].astype("i8") + np.repeat(v0 - self.vs[b], nf)[:, None]).astype("u4"), self.E[ie], (self.ef[ie].astype("i8") + np.repeat(f0 - self.fs[b], ne)).astype("u4")


## Grid size and origin of a region.
#  @param region name of the region
#  @return dict from app/data/REGION/meta.json
def region_info(region): return json.load(open(ROOT / "app/data" / region / "meta.json"))


def read_layer(region, name, win):
    """One layer of a window, copied from disk. The file is not held open, so the build can replace it

    @param region name of the region
    @param name   layer: dtm ground, bld buildings, can tree tops, cb bottom of the crowns
    @param win    window {c0, r0, w, h, step} as in docs/ISLAND.md
    @return int16 array h x w in decimetres, row 0 = north"""
    k = win["step"]; a = np.load(ROOT / "data/rt" / region / f"{name}{'' if k == 1 else 10}.npy", mmap_mode="r"); r, c = win["r0"] // k, win["c0"] // k
    return np.array(a[r:r + win["h"], c:c + win["w"]])


def free_memory():
    """Give the graphics card what Dr.Jit keeps for later. Without this a large window pushes other programs, and itself, out of its 8 GB"""
    import drjit as dr
    gc.collect()
    for _ in range(2): dr.sync_thread(); dr.flush_malloc_cache()


class RayScene:
    """Terrain and buildings of one window of a region, {c0, r0, w, h, step} as in docs/ISLAND.md; without a window, the whole region.

    Coordinates are metres from the window's south-west corner, on a curved earth: a point at height z and x metres from the centre of the window
    is moved to x (1 + z / RE), z - x^2 / 2 RE. That is the surface of a sphere of 4/3 of the earth, so straight rays between any two points clear or hit
    what they should, whichever station they come from, and one scene serves them all.
    @see sionna_modifications"""
    def __init__(self, region, win=None):
        """Load the window and build the Sionna scene: buildings of concrete, terrain that only blocks

        @param region name of the region
        @param win    window {c0, r0, w, h, step}, or None for the whole region at step 1
        @see sionna_modifications"""
        import mitsuba as mi, sionna.rt as rt
        self.mi, self.rt, self.lock = mi, rt, GPU
        m = region_info(region); win = win or dict(c0=0, r0=0, w=m["w"], h=m["h"], step=1)
        self.dtm, self.can, self.bld, self.cb = (read_layer(region, n, win).astype("f4") / 10 for n in ("dtm", "can", "bld", "cb")); self.cb = abs(self.cb)  # cb: clear trunk under street-tree crowns
        self.cell, self.H, self.W = m["cell"] * win["step"], win["h"], win["w"]; self.stride, self.out = 2, 2 * self.cell
        self.e0, self.n0 = m["e0"] + win["c0"] * m["cell"], m["n1"] - win["r0"] * m["cell"] - self.H * self.cell; x, y = self.e0 - m["e0"], self.n0 - (m["n1"] - m["h"] * m["cell"]); self.mid = np.array([self.W, self.H]) * self.cell / 2
        v, f, E, self.ef = Buildings(region).near(x - MARGIN, y - MARGIN, x + self.W * self.cell + MARGIN, y + self.H * self.cell + MARGIN); off = np.array([x, y, 0], "f8")
        self.faces = len(f); o = E[:, :3] - off; a, b = self.bow(o), self.bow(o + E[:, 3:6] * E[:, 6:7]); d = b - a; L = np.linalg.norm(d, axis=1)
        self.edges = {"o": a.astype("f4"), "d": (d / L[:, None]).astype("f4"), "L": L.astype("f4"), "n0": self._lean(o, E[:, 7:10]), "nn": self._lean(o, E[:, 10:13]), "f0": self.ef}
        with GPU:
            s = self.scene = rt.load_scene(None)
            # Concrete per ITU-R P.2040 (sigma = 0.0462 f^0.7822), extrapolated below its 1 GHz limit
            self.wall = rt.RadioMaterial("wall", thickness=0.25, relative_permittivity=5.24, conductivity=0.024)
            self.ground = rt.RadioMaterial("ground", thickness=1.0, relative_permittivity=1.0, conductivity=0.0)
            if not len(f): v, f = np.array([[0, 0, -99], [1, 0, -99], [0, 1, -99]], "f4") + off, np.array([[0, 1, 2]], "u4")  # open sea: something to put in the scene
            s.edit(add=[rt.SceneObject(mi_mesh=self._mesh("buildings", v - off, f), name="buildings", radio_material=self.wall),
                        rt.SceneObject(mi_mesh=self._sheet(TERRAIN[win["step"]], 0.0), name="terrain", radio_material=self.ground)])
            s.tx_array = s.rx_array = rt.PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V")
            self.sheets, self.solver = {}, _load_solver()(); self.last = (None, None)

    def close(self):
        """Give the graphics memory back. The scene cannot be used afterwards"""
        with GPU: self.__dict__.clear(); free_memory()

    ## Bend points onto the curved earth: x + x z / RE, z - x^2 / 2 RE, with x from the middle of the window.
    #  @param p n x 3, m from the window's south-west corner, height above sea level
    #  @return the same points in scene coordinates
    #  @see sionna_modifications
    def bow(self, p):
        x = p[:, :2] - self.mid; return np.concatenate([p[:, :2] + x * p[:, 2:] / RE, p[:, 2:] - (x * x).sum(1, keepdims=True) / (2 * RE)], 1)

    ## Undo bow(), to about a millimetre at worst (100 m up, 25 km from the middle).
    #  @param p n x 3 in scene coordinates
    #  @return n x 3, m from the window's south-west corner, height above sea level
    def unbow(self, p):
        x = p[:, :2] - self.mid; z = p[:, 2:] + (x * x).sum(1, keepdims=True) / (2 * RE); return np.concatenate([p[:, :2] - x * z / RE, z], 1)

    def _lean(self, p, n):
        """A direction at p, turned with the ground there

        @param p n x 3 points, not bent yet
        @param n n x 3 directions there
        @return n x 3 float32 directions in scene coordinates (first order in distance / RE, so not exactly unit length)"""
        t = (p[:, :2] - self.mid) / RE; return np.concatenate([n[:, :2] + n[:, 2:] * t, n[:, 2:] - (n[:, :2] * t).sum(1, keepdims=True)], 1).astype("f4")

    ## A Mitsuba mesh on the curved earth.
    #  @param name name of the mesh
    #  @param v    vertices before bow()
    #  @param f    triangles
    #  @return mi.Mesh
    def _mesh(self, name, v, f):
        mesh = self.mi.Mesh(name, len(v), len(f)); p = self.mi.traverse(mesh); p["vertex_positions"] = self.bow(v).astype("f4").ravel(); p["faces"] = f.astype("u4").ravel(); p.update(); return mesh

    def _sheet(self, step, lift):
        """Terrain grid as a mesh whose triangles come in pairs, two per step x step cell, row 0 = north

        @param step size of a cell, m
        @param lift metres added to the ground: 0 for the terrain, the antenna height for the surface Sionna measures on
        @return mi.Mesh"""
        k = step // self.cell; ny, nx = self.H // k, self.W // k
        iy = np.minimum(np.arange(ny + 1) * k, self.H - 1); ix = np.minimum(np.arange(nx + 1) * k, self.W - 1)
        z = self.dtm[np.ix_(iy, ix)] + lift
        X, Y = np.meshgrid(np.arange(nx + 1) * step, self.H * self.cell - np.arange(ny + 1) * step)
        v = np.stack([X, Y, z], -1).reshape(-1, 3)
        a = (np.arange(ny)[:, None] * (nx + 1) + np.arange(nx)).reshape(-1)
        b, c, d = a + 1, a + nx + 1, a + nx + 2
        f = np.stack([np.stack([a, c, d], 1), np.stack([a, d, b], 1)], 1).reshape(-1, 3).astype("u4")
        return self._mesh(f"sheet{step}_{lift}", v, f)

    def _tune(self, f_mhz):
        """Set the frequency, and the conductivity of concrete that goes with it (ITU-R P.2040, also used below its 1 GHz limit)

        @param f_mhz frequency in MHz"""
        self.f = f_mhz; self.scene.frequency = f_mhz * 1e6
        self.wall.conductivity = 0.0462 * (f_mhz / 1000) ** 0.7822

    def pos(self, t):
        """Metres from the window's south-west corner, on the curved earth

        @param t station {e, n, z}: SVY21 metres and height above sea level
        @return [x, y, z] in scene coordinates"""
        return self.bow(np.array([[t["e"] - self.e0, t["n"] - self.n0, t["z"]]], float))[0].tolist()

    def _place(self, tx, rx=None):
        """Put the transmitter, and the receiver if there is one, in the Sionna scene in place of earlier ones

        @param tx station {e, n, z}
        @param rx station {e, n, z} or None"""
        for n in list(self.scene.transmitters): self.scene.remove(n)
        for n in list(self.scene.receivers): self.scene.remove(n)
        self.scene.add(self.rt.Transmitter("tx", self.pos(tx)))
        if rx: self.scene.add(self.rt.Receiver("rx", self.pos(rx)))

    def coverage(self, f_mhz, tx, rx_height=1.5, samples=5e7, depth=None, reflect=True, ant=None):
        """Path loss (dB, isotropic, or with the transmitting antenna's pattern below its peak) per 2 x 2 cells, row 0 = north. inf = nothing arrives.
        Bounces: 8 below 1 GHz, where they still add power and cost little; 4 above, because real walls are not smooth mirrors there (assumed).

        @param f_mhz     frequency in MHz
        @param tx        station {e, n, z}
        @param rx_height receiving antenna above ground, m
        @param samples   rays launched for the reflections. From DENSE on, the bent paths are worked out more closely too
        @param depth     most bounces, or None for the rule above
        @param reflect   False: direct and bent paths only
        @param ant       antenna of the transmitter as in pattern_loss, or None
        @return (float32 array of losses in dB, seconds it took)
        @see sionna_modifications"""
        with self.lock:
            t0 = time.time(); self._tune(f_mhz); ant = ant and {**ant, "f": f_mhz, "lean": self._up(tx)}; g = self.exact(np.array(self.pos(tx)), rx_height, ant=ant, dense=samples >= DENSE)
            big = self.W * self.H > 4e6
            if big: free_memory()
            if reflect:
                from sionna.rt.scene_utils import extend_scene_with_mesh
                self._place(tx); self.solver.ant = ant
                if len(self.sheets) >= (1 if big else 3) and rx_height not in self.sheets: self.sheets.clear()
                if rx_height not in self.sheets: sheet = self._sheet(self.out, rx_height); self.sheets[rx_height] = sheet, extend_scene_with_mesh(self.scene.mi_scene, sheet)  # kept, or Sionna builds it again for every map
                sheet, both = self.sheets[rx_height]
                rm = self.solver(self.scene, measurement_surface=sheet, modified_scene=both, samples_per_tx=int(samples), max_depth=depth or (8 if f_mhz < 1000 else 4), los=False, refraction=False, diffraction=False)
                g = g + np.array(rm.path_gain).reshape(self.H // self.stride, self.W // self.stride, 2).mean(-1); del rm
                if big: free_memory()
        with np.errstate(divide="ignore"):
            return (-10 * np.log10(g)).astype("<f4"), time.time() - t0

    ## How far "up" at a station leans from "up" in the scene, east and north, in radians.
    #  @param t station {e, n, z}
    #  @return [east, north], for the lean entry of an antenna
    def _up(self, t): return ((np.array([t["e"] - self.e0, t["n"] - self.n0]) - self.mid) / RE).tolist()

    # ---------- direct and bent paths, solved exactly ----------
    def _seen_edges(self, tx, spots=9):
        """Edges the station can see at one of a few points along them, with face 0 turned toward it

        @param tx    station in scene coordinates
        @param spots points tested along each edge
        @return dict of arrays, one row per edge: o start, d direction, L length, n0 and nn normals, f0 triangle. The last station is remembered
        @see sionna_modifications"""
        import drjit as dr
        from sionna.rt.utils import spawn_ray_to
        if self.last[0] == tuple(tx): return dict(self.last[1])
        mi, E = self.mi, self.edges; front = np.einsum("ij,ij->i", tx - E["o"], E["n0"]) > 0; back = np.einsum("ij,ij->i", tx - E["o"], E["nn"]) > 0; k = np.flatnonzero(front | back); W = {n: a[k] for n, a in E.items()}
        if len(k):
            P = lambda a, T=mi.Point3f: T(*[mi.Float(np.ascontiguousarray(a[:, i], "f4")) for i in range(3)]); d, L = P(W["d"], mi.Vector3f), mi.Float(W["L"]); a = P(W["o"]) + 0.05 * dr.normalize(P(W["n0"], mi.Vector3f) + P(W["nn"], mi.Vector3f)); T0 = dr.repeat(mi.Point3f(*[float(x) for x in tx]), len(k)); seen = dr.zeros(mi.Bool, len(k))
            for i in range(spots): seen |= ~self.scene.mi_scene.ray_test(spawn_ray_to(T0, a + d * (L * dr.opaque(mi.Float, (i + 0.5) / spots))), active=~seen) & ~seen; dr.eval(seen)
            j = np.flatnonzero(np.array(seen)); W = {n: a[j] for n, a in W.items()}; k = k[j]
        swap = ~front[k]
        for n, m in (("n0", "nn"), ("nn", "n0")): W[n + "_"] = np.where(swap[:, None], W[m], W[n])
        W["n0"], W["nn"] = W.pop("n0_"), W.pop("nn_"); W["o"] = np.where(swap[:, None], W["o"] + W["d"] * W["L"][:, None], W["o"]); W["d"] = np.where(swap[:, None], -W["d"], W["d"])
        self.last = (tuple(tx), W); return dict(W)

    def _clear(self, a, b):
        """Is the straight line free?

        @param a n x 3 points in scene coordinates
        @param b n x 3 points
        @return n booleans, True where nothing stands between a and b"""
        from sionna.rt.utils import spawn_ray_to
        P = lambda x: self.mi.Point3f(*[self.mi.Float(np.ascontiguousarray(x[:, i], "f4")) for i in range(3)])
        return ~np.array(self.scene.mi_scene.ray_test(spawn_ray_to(P(a), P(b))))

    def _points(self, rx_height, sub):
        """Receiving points on the graphics card, sub x sub per map cell in map order, on the ground plus the antenna height; their map cell; False under buildings

        @param rx_height receiving antenna above ground, m
        @param sub       points per map cell in each direction
        @return (points, map cell of each, True where out of doors, the last one again as a numpy array)"""
        import drjit as dr, mitsuba as mi
        k = self.stride; ny, nx = self.H // k, self.W // k; z = mi.Float(self.dtm[np.ix_(np.minimum(np.arange(ny + 1) * k, self.H - 1), np.minimum(np.arange(nx + 1) * k, self.W - 1))].ravel())
        n = dr.arange(mi.UInt, ny * sub * nx * sub); r, c = n // (nx * sub), n % (nx * sub); i, j = r // sub, c // sub; fy, fx = (mi.Float(r % sub) + 0.5) / sub, (mi.Float(c % sub) + 0.5) / sub; at = lambda a, b: dr.gather(mi.Float, z, (i + a) * (nx + 1) + j + b)
        h = (at(0, 0) * (1 - fx) + at(0, 1) * fx) * (1 - fy) + (at(1, 0) * (1 - fx) + at(1, 1) * fx) * fy + rx_height; x, y = (mi.Float(c) + 0.5) / sub * self.out - self.mid[0], self.mid[1] - (mi.Float(r) + 0.5) / sub * self.out
        P = mi.Point3f(x + x * h / RE + self.mid[0], y + y * h / RE + self.mid[1], h - (x * x + y * y) / (2 * RE)); q = (np.arange(ny * sub) + 0.5) * k // sub, (np.arange(nx * sub) + 0.5) * k // sub
        free = (self.bld[np.ix_(*(a.astype(int) for a in q))] <= rx_height).ravel(); P, i, z = P, i * nx + j, mi.Bool(free); dr.eval(P, i, z); return P, i, z, free

    @staticmethod
    def _scout_blocks(found, look, lit, used, by, bx, nx, g, share):
        """From what the scouting points received to the blocks in which each edge must be worked out

        @param found list of (edge, scouting point, power) arrays
        @param look  receiving point behind each scouting point
        @param lit   direct power at every receiving point
        @param used  True for each block that has a scouting point
        @param by    blocks north to south
        @param bx    blocks west to east
        @param nx    receiving points in a row
        @param g     points along a block
        @param share smallest part of the power at a scouting point that counts
        @return (edges, blocks): each pair once, strongest first, with the eight blocks round it"""
        if not found or not len(look): return np.zeros(0, "i8"), np.zeros(0, "i8")
        e, q, v = (np.concatenate(a) for a in zip(*found))
        tot = np.bincount(q, v, len(look)) + lit[look]
        big = v > share * tot[q]
        e, q, v = e[big].astype("i8"), look[q[big]].astype("i8"), v[big] / tot[q[big]]
        o = np.argsort(-v); e, r, c = e[o], q[o] // nx // g, q[o] % nx // g
        d = np.array([(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)]); r, c = (r + d[:, :1]).ravel(), (c + d[:, 1:]).ravel(); ok = (r >= 0) & (r < by) & (c >= 0) & (c < bx); ok[ok] &= used[r[ok] * bx + c[ok]]
        key = (np.tile(e, 9) * (by * bx) + r * bx + c)[ok]; _, first = np.unique(key, return_index=True); key = key[np.sort(first)]; return key // (by * bx), key % (by * bx)

    def _scout(self, add, Pn, free, lit, m, ny, nx, g, batch, share):
        """Which edges count in which g x g block of points, seen from one random point out of doors in every block: pairs (edge, block), strongest first,
        with the blocks round them, because a neighbour may be just inside a shadow this one is not in

        @param add   the function of exact() that works out edge-point pairs
        @param Pn    all receiving points
        @param free  True out of doors
        @param lit   direct power at every point
        @param m     number of edges
        @param ny    points north to south
        @param nx    points west to east
        @param g     points along a block
        @param batch most pairs at a time
        @param share as in _scout_blocks
        @return (edges, blocks)
        @see sionna_modifications"""
        import drjit as dr, mitsuba as mi
        by, bx = -(-ny // g), -(-nx // g); luck = np.zeros((by * g, bx * g), "f4"); luck[:ny, :nx] = np.random.default_rng(1).random((ny, nx), "f4") * free.reshape(ny, nx); luck = luck.reshape(by, g, bx, g).swapaxes(1, 2).reshape(by * bx, -1)
        k = luck.argmax(1); used = luck[np.arange(len(k)), k] > 0; b = np.flatnonzero(used); r, c = b // bx * g + k[b] // g, b % bx * g + k[b] % g; look = r * nx + c; n = len(look)
        if not n: return np.zeros(0, "i8"), np.zeros(0, "i8")
        few, found, step = mi.UInt(look.astype("u4")), [], max(1, int(batch // n))
        near = dr.gather(mi.Point3f, Pn, few), mi.Float(lit[look].astype("f4")); dr.eval(near)  # side by side in memory: three times faster
        for i in range(0, m, step): k = min(step, m - i); add(dr.repeat(dr.arange(mi.UInt, k) + dr.opaque(mi.UInt, i), n), dr.tile(dr.arange(mi.UInt, n), k), mi.Bool(True), found, near)
        return self._scout_blocks(found, look, lit, used, by, bx, nx, g, share)

    def exact(self, tx, rx_height, sub=2, batch=6e7, ant=None, dense=False, only=None):
        """Power gain by the direct ray and by every single bend over a visible building edge, averaged over each cell. The bend point
        on an edge follows from geometry, so nothing is left to chance: one shadow test per leg, then the wedge field.
        Of the bends less than half a wave longer than the straight line, the strongest is added in step with it (that is what makes the shadow edge right);
        everything else is added by power.
        A first look at one point in every block of SCOUT x SCOUT cells tells which edges count there; only those, and the edges close by, are worked out in full.
        `only`: numbers of a few map cells to work out, every edge at every one of them, as a reference (tests/far.py).

        @param tx        station in scene coordinates
        @param rx_height receiving antenna above ground, m
        @param sub       points per map cell in each direction
        @param batch     most edge-point pairs at a time
        @param ant       antenna as in pattern_loss, with lean, or None
        @param dense     use the closer settings: the second value of SCOUT, SHARE and LEAST
        @param only      sorted numbers of map cells, or None for the whole map
        @return linear power gain with an isotropic receiver, one per map cell (rows from the north), or one per number in `only`
        @see sionna_modifications"""
        import drjit as dr, mitsuba as mi
        from sionna.rt.utils import spawn_ray_to
        from sionna.rt.utils.wedges import WedgeGeometry
        ny, nx = self.H // self.stride * sub, self.W // self.stride * sub; Pn, C, F, free = self._points(rx_height, sub); n = len(free)
        if only is not None: k = np.flatnonzero(np.isin(np.array(C), only)); C, free, n = mi.UInt(np.searchsorted(only, np.array(C)[k]).astype("u4")), free[k], len(k); Pn, F = dr.gather(mi.Point3f, Pn, mi.UInt(k.astype("u4"))), mi.Bool(free)
        lam = float(np.array(self.scene.wavelength)[0]); norm = (lam / 4 / np.pi) ** 2 / sub**2; sc = self.scene.mi_scene
        P3 = lambda a, T=mi.Point3f: T(*[mi.Float(np.ascontiguousarray(a[:, i], "f4")) for i in range(3)]); T0 = mi.Point3f(*[float(x) for x in tx]); out = dr.zeros(mi.Float, n // sub**2)
        lit = F & ~sc.ray_test(spawn_ray_to(dr.repeat(T0, n), Pn), active=F); aim = lambda d: norm if ant is None else norm * dr.power(10, -0.1 * pattern_loss(ant, d, dr)); g = aim(dr.normalize(Pn - T0)) / dr.squared_norm(Pn - T0); dr.scatter_add(out, g, C, lit)
        straight = dr.select(lit, dr.sqrt(g), 0); re, im, top, apart = (dr.zeros(mi.Float, n) for _ in range(4)); dr.eval(out, straight, re, im, top)  # the strongest near bend as a field, and power of the rest
        W = self._seen_edges(np.asarray(tx, float)); m = len(W["L"]); o = np.argsort(np.linalg.norm(W["o"] + W["d"] * W["L"][:, None] / 2 - tx, axis=1) / W["L"]); W = {k: a[o] for k, a in W.items()}
        mesh = mi.MeshPtr(self.scene.objects["buildings"].mi_mesh); f0 = mi.UInt(W["f0"].astype("u4")); self.seen, self.pairs = m, 0; mid = W["o"] + W["d"] * W["L"][:, None] / 2
        w = WedgeGeometry(mesh, f0, f0, mi.UInt(0), P3(W["o"]), P3(W["d"], mi.Vector3f), mi.Float(W["L"].astype("f4")), P3(W["n0"], mi.Normal3f), P3(W["nn"], mi.Normal3f)); w.shape = mesh
        row, col = mi.Int(((self.H * self.cell - mid[:, 1]) * sub / self.out).astype("i4")), mi.Int((mid[:, 0] * sub / self.out).astype("i4"))
        ## Bend point for edges iw and points ip: receiving point, vector to it from the start of the edge, distance along the edge, bend point
        def bend(iw, ip, Pn):
            g = lambda T, a: dr.gather(T, a, iw); o, d = g(mi.Point3f, w.o), g(mi.Vector3f, w.e_hat); p = dr.gather(mi.Point3f, Pn, ip); a, b = T0 - o, p - o
            za, zb = dr.dot(a, d), dr.dot(b, d); ra, rb = dr.safe_sqrt(dr.squared_norm(a) - za * za), dr.safe_sqrt(dr.squared_norm(b) - zb * zb); t = za + (zb - za) * ra / (ra + rb)
            return p, b, t, o + d * t
        ## Work out pairs of edges iw and points ip where ok, and add them to the map; with scout, only list what each edge gives at the few points
        def add(iw, ip, ok, scout=None, few=None):
            Pn, had = few or (P0, None)
            p, b, t, q = bend(iw, ip, Pn); s1, s2 = dr.norm(q - T0), dr.norm(p - q); extra = 4 * (s1 + s2 - dr.norm(p - T0)) / lam  # square of the knife-edge v
            ok &= (dr.gather(mi.Bool, F, ip) if scout is None else True) & (t > 0) & (t < dr.gather(mi.Float, w.length, iw)) & (s1 > 0.5) & (s2 > 0.5) & ((dr.dot(b, dr.gather(mi.Normal3f, w.n0, iw)) > 1e-3) | (dr.dot(b, dr.gather(mi.Normal3f, w.nn, iw)) > 1e-3))
            ok &= norm / dr.square(s1 + s2) / (1 + extra) > dr.maximum(1e-19, SKIP * (0 if only is not None else dr.gather(mi.Float, out, dr.gather(mi.UInt, C, ip))) if scout is None else SHARE[dense] / 3 * dr.gather(mi.Float, had, ip))  # an upper bound: skip what cannot add to what is there
            j = dr.compress(ok); n = dr.width(j); self.pairs += n
            if not n: return
            iw, ip = dr.gather(mi.UInt, iw, j), dr.gather(mi.UInt, ip, j); p, b, t, q = bend(iw, ip, Pn); W1 = dr.gather(WedgeGeometry, w, iw); W1.shape = mesh; away = q + 0.05 * dr.normalize(W1.n0 + W1.nn); src = dr.repeat(T0, n)
            hit = ~sc.ray_test(spawn_ray_to(p, away)); hit &= ~sc.ray_test(spawn_ray_to(src, away), active=hit)  # the leg to the ground first: it is blocked 99 times in 100
            s1, s2 = dr.norm(q - src), dr.norm(p - q); E = wedge_field(self.f, W1.e_hat, W1.n0, W1.nn, src - q, p - q, s1, s2) * dr.sqrt(aim(dr.normalize(q - src))); g = dr.squared_norm(E)
            if scout is not None:
                # Direct power, pruning bound and accumulated bends must all include norm.
                h = dr.compress(hit)
                scout.append([np.array(dr.gather(type(a), a, h)) for a in (iw, ip, g)])
                dr.scatter_add(had, g, ip, hit)
                dr.eval(had)
                return
            to = p - src; s0 = dr.norm(to); along = dr.dot(q - src, to) / s0; off = dr.squared_norm(q - src - to * (along / s0)); late = dr.select((along > 0) & (along < s0), off / (s1 + along) + off / (s2 + s0 - along), s1 + s2 - s0);  # exact also where the difference of long distances would lose millimetres
            near = hit & (late < lam / 2); E = E * dr.exp(mi.Complex2f(0, -2 * dr.pi / lam * late))
            dr.scatter_add(out, g, dr.gather(mi.UInt, C, ip), hit); dr.scatter_add(apart, g, ip, hit)
            dr.scatter_reduce(dr.ReduceOp.Max, top, g, ip, near); dr.eval(out, apart, top); best = near & (g == dr.gather(mi.Float, top, ip)); dr.scatter(re, E.real, ip, best); dr.scatter(im, E.imag, ip, best); dr.eval(re, im)
        P0 = Pn
        if only is not None or m * n <= FEW:
            for i in range(0, m, step := max(1, int(batch // n))): k = min(step, m - i); add(dr.repeat(dr.arange(mi.UInt, k) + dr.opaque(mi.UInt, i), n), dr.tile(dr.arange(mi.UInt, n), k), mi.Bool(True))
        else:
            size = SCOUT[dense] * sub; r = int(LEAST[dense] / self.out * sub); side = 2 * r + 1; e, b = self._scout(add, Pn, free, np.array(g * lit), m, ny, nx, size, batch, SHARE[dense]); bx = -(-nx // size)
            y0, x0 = b // bx * size, b % bx * size; ey, ex = (np.array(a)[e] for a in (row, col)); far = (np.maximum(abs(y0 - ey), abs(y0 + size - 1 - ey)) > r) | (np.maximum(abs(x0 - ex), abs(x0 + size - 1 - ex)) > r); e, y0, x0 = e[far], y0[far], x0[far]; self.blocks = len(e); n = size * size
            E_, Y_, X_ = mi.UInt(e.astype("u4")), mi.Int(y0.astype("i4")), mi.Int(x0.astype("i4"))
            for i in range(0, len(e), step := int(batch // n)):
                k = min(step, len(e) - i); j = dr.repeat(dr.arange(mi.UInt, k) + dr.opaque(mi.UInt, i), n); u = dr.tile(dr.arange(mi.UInt, n), k); iw = dr.gather(mi.UInt, E_, j); y, x = dr.gather(mi.Int, Y_, j) + mi.Int(u // size), dr.gather(mi.Int, X_, j) + mi.Int(u % size)
                ok = (y < ny) & (x < nx) & ((dr.abs(y - dr.gather(mi.Int, row, iw)) > r) | (dr.abs(x - dr.gather(mi.Int, col, iw)) > r)); add(iw, dr.select(ok, mi.UInt(y * nx + x), 0), ok)
            for i in range(0, m, step := max(1, int(batch // side**2))):  # close to an edge its light is wanted in any case
                k = min(step, m - i); iw = dr.repeat(dr.arange(mi.UInt, k) + dr.opaque(mi.UInt, i), side**2); u = dr.tile(dr.arange(mi.UInt, side**2), k)
                y, x = dr.gather(mi.Int, row, iw) + mi.Int(u // side) - r, dr.gather(mi.Int, col, iw) + mi.Int(u % side) - r; ok = (y >= 0) & (y < ny) & (x >= 0) & (x < nx); add(iw, dr.select(ok, mi.UInt(y * nx + x), 0), ok)
        g = np.array(dr.maximum(apart - top, 0) + dr.square(straight + re) + dr.square(im))
        if only is not None: return np.bincount(np.array(C), g, len(only))
        g = g.reshape(ny, nx); return g.reshape(ny // sub, sub, nx // sub, sub).sum((1, 3))

    def _foliage_m(self, pts):
        """Metres of a polyline inside tree crowns

        @param pts points in scene coordinates
        @return metres, sampled about every 2.5 m"""
        tot = 0.0
        for p, q in zip(pts[:-1], pts[1:]):
            L = float(np.linalg.norm(q - p)); n = max(2, int(L / 2.5)); s = self.unbow(p + (q - p) * ((np.arange(n) + .5) / n)[:, None])
            c = np.clip((s[:, 0] / self.cell).astype(int), 0, self.W - 1)
            r = np.clip(self.H - 1 - (s[:, 1] / self.cell).astype(int), 0, self.H - 1)
            tot += L * float(((s[:, 2] < self.dtm[r, c] + self.can[r, c]) & (s[:, 2] >= self.dtm[r, c] + self.cb[r, c])).mean())
        return tot

    def _finite_wall_loss(self, f_mhz, pts, kinds):
        """Ray tracing treats walls as endless mirrors and corners as endless edges. Shorter than the first Fresnel zone, they return less:
        |F| ~ sqrt(2) H / sqrt(lambda d1 d2 / (d1 + d2)), the small-slit limit of the Fresnel integral.

        @param f_mhz frequency in MHz
        @param pts   the path: station, interaction points, station, in scene coordinates
        @param kinds what happens at each interaction point: "reflection", "diffraction", ...
        @return extra loss in dB, summed over the interactions, 0 or more
        @see sionna_modifications"""
        seg = [np.linalg.norm(q - p) for p, q in zip(pts[:-1], pts[1:])]; loss = 0.0; pts = self.unbow(np.array(pts, float))
        for i, k in enumerate(kinds):
            c, r = int(pts[i + 1][0] / self.cell), int(self.H - pts[i + 1][1] / self.cell)
            if not (0 <= c < self.W and 0 <= r < self.H): continue
            h = max(float(self.bld[max(0, r - 2):r + 3, max(0, c - 2):c + 3].max()), 3.0)
            # rooftop edges are long and need no correction; vertical corners are only as long as the wall is tall
            if k == "diffraction" and pts[i + 1][2] - self.dtm[r, c] > h - 1.5: continue
            d1, d2 = sum(seg[:i + 1]), sum(seg[i + 1:])
            loss += max(0.0, -20 * np.log10(1.414 * h / np.sqrt(299.79 / f_mhz * d1 * d2 / (d1 + d2))))
        return float(loss)

    def _bends(self, f_mhz, tx, rx):
        """Every single bend between two points: (bend point, complex field) for a source that gives exp(-jkr)/r

        The field includes the phase of the whole way, unlike the path coefficients of Sionna.
        @param f_mhz frequency in MHz
        @param tx    transmitter in scene coordinates
        @param rx    receiver in scene coordinates
        @return list of (point, field), without those under 1% of the strongest field
        @see sionna_modifications"""
        import mitsuba as mi
        W = self._seen_edges(tx); o, d = W["o"], W["d"]; a, b = tx - o, rx - o; za, zb = (np.einsum("ij,ij->i", x, d) for x in (a, b)); ra, rb = (np.sqrt(np.maximum((x * x).sum(1) - z * z, 0)) for x, z in ((a, za), (b, zb)))
        t = za + (zb - za) * ra / np.maximum(ra + rb, 1e-9); q = o + d * t[:, None]; ok = (t > 0) & (t < W["L"]) & ((np.einsum("ij,ij->i", b, W["n0"]) > 1e-3) | (np.einsum("ij,ij->i", b, W["nn"]) > 1e-3)); s1, s2 = np.linalg.norm(q - tx, axis=1), np.linalg.norm(rx - q, axis=1); k = np.flatnonzero(ok & (s1 > 0.5) & (s2 > 0.5))
        if not len(k): return []
        out = W["n0"][k] + W["nn"][k]; away = q[k] + 0.05 * out / np.linalg.norm(out, axis=1)[:, None]; k = k[self._clear(np.broadcast_to(tx, away.shape), away) & self._clear(np.broadcast_to(rx, away.shape), away)]
        if not len(k): return []
        P = lambda x: mi.Vector3f(*[mi.Float(x[k, c].astype("f4")) for c in range(3)]); E = wedge_field(f_mhz, P(d), P(W["n0"]), P(W["nn"]), P(tx - q), P(rx - q), mi.Float(s1[k].astype("f4")), mi.Float(s2[k].astype("f4")))
        E = (np.array(E.real) + 1j * np.array(E.imag)) * np.exp(-2j * np.pi * f_mhz / 299.79 * (s1 + s2)[k]); keep = abs(E) > 0.01 * abs(E).max(); return list(zip(q[k][keep], E[keep]))

    def _bend_fix(self, f_mhz, bends):
        """Sionna's wedge field against the right one, as a complex factor per bend: (point, vector back, vector on, length before, length after)

        @param f_mhz frequency in MHz
        @param bends list of such tuples
        @return complex factors to multiply Sionna's path coefficients with. 1 where no known edge lies within 0.3 m
        @see sionna_modifications"""
        import mitsuba as mi
        E = self.edges; out = np.ones(len(bends), complex); keep, k = [], []
        for i, (q, *_) in enumerate(bends):
            t = np.clip(np.einsum("ij,ij->i", q - E["o"], E["d"]), 0, E["L"]); d = np.linalg.norm(E["o"] + E["d"] * t[:, None] - q, axis=1); j = int(d.argmin())
            if d[j] < 0.3: keep.append(i); k.append(j)
        if not keep: return out
        P = lambda a: mi.Vector3f(*[mi.Float(np.asarray(a, "f4")[:, c].copy()) for c in range(3)]); a, b, s1, s2 = (np.array([bends[i][c] for i in keep]) for c in (1, 2, 3, 4)); n0, nn, d = E["n0"][k].copy(), E["nn"][k].copy(), E["d"][k].copy()
        turn = np.einsum("ij,ij->i", a, n0) < 0; n0[turn], nn[turn], d[turn] = nn[turn].copy(), n0[turn].copy(), -d[turn]; a = a / np.linalg.norm(a, axis=1)[:, None] * s1[:, None]; b = b / np.linalg.norm(b, axis=1)[:, None] * s2[:, None]
        F = [np.array(e.real) + 1j * np.array(e.imag) for e in (wedge_field(f_mhz, P(d), P(n0), P(nn), P(a), P(b), mi.Float(s1.astype("f4")), mi.Float(s2.astype("f4")), stock=x) for x in (False, True))]
        with np.errstate(all="ignore"): g = F[0] / F[1]
        out[keep] = np.where(np.isfinite(g) & (abs(g) > 1e-4), g, 1); return out

    def link(self, f_mhz, tx, rx, depth=5, samples=4e6):
        """Individual rays between two stations, strongest first, with foliage metres along each

        Reflections and mixed paths come from Sionna's PathSolver, single bends from _bends. Isotropic antennas.
        @param f_mhz   frequency in MHz
        @param tx      station {e, n, z}
        @param rx      station {e, n, z}
        @param depth   most interactions on a path
        @param samples rays launched to find paths
        @return {"paths": up to 40 of {loss dB, phase rad, kinds, len m, foliage m, pts [[e, n, z], ...]}, "ms": time taken}
        @see sionna_modifications"""
        with self.lock:
            t0 = time.time(); self._tune(f_mhz); self._place(tx, rx)
            P = self.rt.PathSolver()(self.scene, max_depth=depth, samples_per_src=int(samples), refraction=False, diffraction=True)
            a = np.array(P.a[0]) + 1j * np.array(P.a[1]); ok = np.array(P.valid).reshape(-1)
            n = ok.size
            a = a.reshape(-1, n)[0] if n else np.zeros(0, complex); V = np.array(P.vertices).reshape(-1, n, 3) if n else np.zeros((0, 0, 3)); I = np.array(P.interactions).reshape(-1, n) if n else np.zeros((0, 0), int)
        s, e = np.array(self.pos(tx)), np.array(self.pos(rx)); paths, bent, bends = [], [], []
        for i in np.flatnonzero(ok & (abs(a) > 0)):
            pts = [s] + [V[d, i] for d, k in enumerate(I[:, i]) if k != 0] + [e]; at = [j + 1 for j, k in enumerate(k for k in I[:, i] if k != 0) if k == 8]
            if len(at) == 1: j = at[0]; seg = [np.linalg.norm(q - p) for p, q in zip(pts[:-1], pts[1:])]; bent.append(i); bends.append((pts[j], pts[j - 1] - pts[j], pts[j + 1] - pts[j], sum(seg[:j]), sum(seg[j:])))
        if bent:
            with self.lock: a[bent] *= self._bend_fix(f_mhz, bends)
        ## One path as the app gets it, with points back in SVY21 metres and heights above sea level
        def path(loss, phase, kinds, pts): return {"loss": loss, "phase": phase, "kinds": kinds, "len": float(sum(np.linalg.norm(q - p) for p, q in zip(pts[:-1], pts[1:]))), "foliage": round(self._foliage_m(pts), 1),
            "pts": [[round(float(p[0]) + self.e0, 1), round(float(p[1]) + self.n0, 1), round(float(p[2]), 1)] for p in self.unbow(np.array(pts, float))]}
        with self.lock: single = self._bends(f_mhz, s, e)  # Sionna finds edges with random rays and misses some, so its own single bends are replaced
        for q, E in single: paths.append(path(float(-20 * np.log10(abs(E) * 299.79 / f_mhz / 4 / np.pi)), float(np.angle(E)), ["diffraction"], [s, q, e]))
        for i in np.flatnonzero(ok & (abs(a) > 0)):
            hops = [(int(k), V[d, i]) for d, k in enumerate(I[:, i]) if k != 0]
            pts = [s] + [v for _, v in hops] + [e]
            kinds = [{1: "reflection", 2: "scatter", 4: "refraction", 8: "diffraction"}.get(k, "other") for k, _ in hops]
            if kinds != ["diffraction"]: paths.append(path(float(-20 * np.log10(abs(a[i]))) + self._finite_wall_loss(f_mhz, pts, kinds), float(np.angle(a[i])), kinds, pts))
        paths.sort(key=lambda p: p["loss"])
        return {"paths": paths[:40], "ms": round((time.time() - t0) * 1e3)}
