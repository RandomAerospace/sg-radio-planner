# How Sionna RT was modified {#sionna_modifications}

This page describes how [raytrace.py](../raytrace.py) uses, changes and replaces parts of NVIDIA Sionna RT 2.2.1.
It is written against the code. Stock file names and line numbers are those of the `sionna-rt` 2.2.1 package (with Mitsuba 3.9.1 and Dr.Jit 1.5.0).

**In short**

- The installed Sionna package is never edited. One file, `radio_map_solver.py`, is read at run time, changed in two places, and saved as a separate copy in `data/rt/_radio_map_solver_patched.py`. The planner loads that copy.
- That patched solver computes reflections only.
- For single links, one method of Sionna's `RadioMaterial` class, the wedge matrix, is replaced in memory by a copy with our formula.
- The direct ray and every single bend round a building edge are computed by our own code, outside Sionna's solvers. That code uses Sionna's scene, its ray tests and some of its math functions.
- No on-air measurement has been compared with any of this.

## 1. Summary of changes

Kinds of change:

- **(a)** source patch, made at run time, to a copy of Sionna's code
- **(b)** a replacement computed outside Sionna's solvers
- **(c)** a correction applied to Sionna's result
- **(d)** only a setting or input of the public API

| Change | Stock behaviour | Our behaviour | Why | Where | Kind |
|---|---|---|---|---|---|
| Ray launch for coverage maps | Rays spread evenly over the sphere (`radio_map_solver.py` lines 618-619) | Rays packed toward the horizon | Distant walls all lie near the horizon | `aimed_rays`, `_load_solver` | a |
| Weight of each ray | The same solid angle for all, `4 pi / N` (lines 669-670) | Each ray's own solid angle, times the antenna gain in its direction | Keeps the power right for uneven rays, and adds the antenna | `aimed_rays`, `pattern_loss` | a |
| Direct ray on maps | Found by the launched rays that hit the map | One shadow test per receiving point | Exact, no sampling noise | `RayScene.exact` | b |
| Single bends on maps | Edges found by rays, then random points on edges and random directions | Every candidate edge listed from the mesh, bend point from geometry | Nothing is left to chance | `find_edges`, `RayScene._seen_edges`, `RayScene.exact` | b |
| Wedge formula | `R0 (d1 - d4) + Rn (d2 - d3)` | `d1 + d2 + R0 d4 + Rn d3` (Luebbers) | Stock form is off by several dB in shadow, see section 5 | `wedge_field` | b |
| Single bends on links | Edges found by rays | All visible edges solved directly. Sionna's own single bends are dropped | Sionna misses some edges | `RayScene._bends`, `RayScene.link` | b |
| Bends combined with reflections on links | Stock wedge formula | The same Luebbers formula, inside Sionna's own wedge matrix | Same formula for all bends | `_fix_wedge` | a |
| Small walls on links | A wall reflects like an endless mirror | Extra loss when the wall is shorter than the Fresnel zone | A low wall far away returns little | `RayScene._finite_wall_loss` | c |
| Solver switches | Direct ray, reflection and refraction on, diffraction off, depth 3 | Coverage: reflection only, depth 8 or 4 | The rest is computed elsewhere | `RayScene.coverage` | d |
| Curved earth | Flat x, y, z | All vertices moved onto a 4/3 earth before the mesh is built | Horizon and hills at long range | `RayScene.bow` | d |
| Ground | Reflects like any material | A material with no reflection | Powers are added without phase, so ground reflection would add up to 3 dB where low antennas lose | `RayScene.__init__` | d |
| Concrete | ITU presets, defined from 1 GHz | Constants set by hand, used from 100 MHz | Presets raise an error below 1 GHz | `RayScene.__init__`, `RayScene._tune` | d |

## 2. The source patches

### The coverage solver

`_load_solver` does this once per scene:

1. Find the installed `radio_map_solver.py` and read it as text.
2. Replace two statements. If either is not found exactly once, stop with "Sionna RT has changed: check the patches in raytrace.py".
3. Write the result to `data/rt/_radio_map_solver_patched.py`. It must be a real file, because Dr.Jit reads the source of the functions it compiles.
4. Load it under a new module name next to the original, and hand it our launch function under the name `AIM`.

The copy still imports everything else (radio map, materials, wedges) from the untouched package.
The copy is generated on your machine. It is not part of this repository.

This is the complete difference, from `diff -u --strip-trailing-cr` on the two files:

```diff
@@ -615,8 +615,7 @@
         tx_indices = dr.repeat(dr.arange(mi.UInt, num_txs), samples_per_tx)
 
         # Spawn rays from the transmitters
-        ray = spawn_ray_from_sources(fibonacci_lattice, samples_per_tx,
-                                     tx_positions)
+        ray, solid_angle = AIM(samples_per_tx, tx_positions, self.ant)
 
         # Weights to account for the antenna array and precoding
         array_w = self._synthetic_array_weighting(scene, ray.d,
@@ -666,8 +665,7 @@
         # Initialized assuming that all the rays initially spawn from the source
         # share the unit sphere equally, i.e., initialized to
         # 4*PI/samples_per_src
-        solid_angle = dr.full(mi.Float, 4.0 * dr.pi * dr.rcp(samples_per_tx),
-                              num_samples)
+        
         # Initialize the electric field
         # Orientation of sources and targets and correspond to-world transforms
         sample_tx_orientation = dr.repeat(tx_orientations, samples_per_tx)
```

On Windows a plain `diff` marks every line, because the copy is written with Windows line endings. The option above ignores that.

### The wedge matrix for links

`_fix_wedge` does the same with one method, `RadioMaterial._diffraction_matrix`. The changed copy exists only in memory, for this process. The two lines that join the four terms are replaced:

```diff
-        real = r_0_real_d14 + r_n_real_d23
-        imag = r_0_imag_d14 + r_n_imag_d23
+        def wall(c): return [r * reduction for r in itu_coefficients_single_layer_slab(dr.maximum(c, 1e-4), eta, self._d, wavelength)[:2]]
+        (te_0, tm_0), (te_n, tm_n) = wall(-dr.dot(ki_local, n0_local)), wall(dr.dot(ko_local, nn_local))
+        across, along = -(d1 + d2 + tm_0 * d4 + tm_n * d3), -(d1 + d2 + te_0 * d4 + te_n * d3)
+        real, imag = mi.Matrix2f(across.real, 0, 0, along.real), mi.Matrix2f(across.imag, 0, 0, along.imag)
```

`across` is the field across the edge (TM reflection), `along` the field along it (TE). Sionna's own angles, terms and changes of basis stay. The minus sign belongs to that basis: a wave that passes unchanged is -1 there. Mixing of the two by slanted rays is left out, as in `wedge_field`.

Version 1.0.0 multiplied Sionna's result by a ratio of two formulas instead. That ratio was wrong where the station saw both faces of a corner.

## 3. Rays aimed at the horizon

Function: `aimed_rays`. It replaces `spawn_ray_from_sources` for the transmitter.

A station on a roof sees nearly all distant walls within a few degrees of the horizon. An even launch sends most rays to the sky and to the nearest streets.
We keep Sionna's Fibonacci lattice, but bend its vertical coordinate.

```text
u.x, u.y   lattice point in the unit square
Z0       = 0.01
q        = ln((1 + Z0) / Z0)                  = 4.615
t        = 2 u.y - 1                          from -1 to 1
|z|      = Z0 (exp(q |t|) - 1)                sine of the elevation, sign of t
azimuth  = 2 pi u.x
```

`N` rays share the range of `t` evenly, so the solid angle of one ray follows from `dz/dt`:

```text
solid angle of a ray = (4 pi / N) q (|z| + Z0)
rays per steradian   = (N / 4 pi) / (q (|z| + Z0))
```

`Z0` sets how tightly rays gather. Compared with an even launch:

| Elevation | Density |
|---|---|
| 0 degrees | 21.7 times as many rays |
| 11.9 degrees | the same |
| 90 degrees | 0.21 times as many |

Half of all rays leave within 5.2 degrees of the horizon.

Sionna's map adds `solid_angle / |cos(angle to the surface)| / cell area` times the squared field (`mesh_radio_map.py` lines 170-208). Giving each ray its own solid angle therefore keeps the result correct on average.

**Antenna pattern.** The scene uses one isotropic, vertically polarised antenna. The real pattern is applied as a factor on the ray weight:

```text
weight = solid angle * 10 ^ (-loss(direction) / 10)
```

`loss` is `pattern_loss`: dB below the peak, from ITU-R F.1336-5 [7], for an omni or a beam. The direct and bent paths use the same function in their own departure direction.
The scene is built on a curved earth, so "up" at the station leans slightly against the scene's z axis. `RayScene._up` supplies that lean.

This weight is safe only because diffuse reflection is off. Stock line 782 resets the solid angle after a diffuse bounce, and that would drop the antenna.

## 4. Direct and single-bend paths, solved directly

Function: `RayScene.exact`, for coverage maps. `RayScene._bends` does the same for one pair of points, without pruning by region.

### 4.1 Finding the edges

`find_edges` works on the triangle mesh, once per region. `Buildings` keeps the result in memory and in `edges.npz`. An edge is kept when:

- two triangles share it,
- both triangles have an area, and the edge is longer than 0.3 m,
- it is convex (it sticks outward),
- the two faces turn by more than about 10 degrees (dot product of the normals below 0.985).

Roof lines and upright wall corners pass. Edges in flat walls do not. Terrain edges are not included.

`RayScene._seen_edges` then keeps the edges that the station can see. It tests 9 points along each edge, each moved 5 cm outward. One free line is enough. "Face 0" is turned toward the station.

### 4.2 Bend point

For a source S, a receiver P, an edge that starts at O with unit direction e:

```text
za = (S - O) . e          ra = distance of S from the edge line
zb = (P - O) . e          rb = distance of P from the edge line
t  = za + (zb - za) ra / (ra + rb)
Q  = O + t e              bend point
```

This is the point where the angles to the edge are equal on both sides (Keller's cone). It is also the shortest way over the edge.
The pair is kept when `0 < t < edge length`, both legs are longer than 0.5 m, and P is in front of at least one face.

### 4.3 Shadow tests

The direct ray is one test from station to receiver. A bend needs two: Q to P first, because that leg is the one usually blocked, then S to Q.
Q is moved 5 cm away from the building for the tests only. Buildings and terrain both block.
Stock Sionna uses the same 5 cm offset.

### 4.4 Adding the paths

Each map cell covers 2 x 2 grid cells: 10 m at step 1, 20 m at step 2. It holds 2 x 2 receiving points. Points under a building are left out. The cell value is the mean power of the four points.

At each point:

```text
late = extra length of the bent way over the straight line
near bend: late < half a wavelength

power = |direct + strongest near bend|^2  +  sum of the power of all other bends
```

- The strongest near bend is added to the direct ray as a field, with phase `-2 pi late / wavelength`. The two belong together at the edge of a shadow: the bent field makes the total continuous there.
- All other bends are added by power, as Sionna does for radio maps.
- `late` is computed from the distance between Q and the straight line, not by subtracting two long distances. Single precision would lose millimetres.

The power of the reflections, from the patched solver, is then added.

### 4.5 Leaving out what cannot matter

A large window has too many pairs of edges and points. Settings for the quick and the dense pass (dense means 4e8 rays or more):

| Constant | Quick | Dense | Meaning |
|---|---|---|---|
| `SCOUT` | 8 | 4 | Block size in map cells |
| `SHARE` | 0.1 | 0.03 | Smallest part of the power at the scouting point that makes an edge count |
| `LEAST` | 400 m | 800 m | Edges this close always count |
| `SKIP` | 0.01 | 0.01 | Skip a pair that cannot reach this part of the power already found in the cell |
| `FEW` | 4e9 | 4e9 | At or below this many pairs there is no scouting |

1. **Scouting** (`RayScene._scout`). One random outdoor point in each block looks at every edge. An edge that gives more than `SHARE` of the total there is worked out in full in that block and the eight blocks round it. The random choice uses a fixed seed, so results repeat.
2. **Close edges.** Every edge is also worked out in full in a square of `LEAST` to each side of its middle.
3. **Pruning.** Before any shadow test, a pair is dropped when this estimate is too small:

```text
v^2      = 4 (s1 + s2 - s0) / wavelength            knife-edge parameter, squared
estimate = (wavelength / 4 pi)^2 / 4 / (s1 + s2)^2 / (1 + v^2)
drop if estimate <= max(1e-19, SKIP * power already in the cell)
```

The `4` is the number of points per cell. While scouting, the limit is `SHARE / 3` of the power already found at that point, not `SKIP`.
The code treats the estimate as an upper bound. That is a working assumption, not a proof.

So "every visible edge" is exact only when nothing is pruned: with `SKIP = 0` and `FEW` very large, as [tests/rays.py](../tests/rays.py) sets for its reference, or with the `only` argument, as in [tests/far.py](../tests/far.py).

## 5. The wedge formula

Function: `wedge_field`. It returns the field for a source that gives `exp(-j k r) / r`, without the phase of the way (`k` is the wavenumber):

```text
E = D / sqrt(s1 s2 (s1 + s2))

d1 = c cot((pi + (phi - phi0)) / 2n) F(k L a+(phi - phi0))
d2 = c cot((pi - (phi - phi0)) / 2n) F(k L a-(phi - phi0))
d3 = c cot((pi + (phi + phi0)) / 2n) F(k L a+(phi + phi0))
d4 = c cot((pi - (phi + phi0)) / 2n) F(k L a-(phi + phi0))

c  = -exp(-j pi/4) / (2 n sqrt(2 pi k) sin(beta))
L  = s1 s2 / (s1 + s2) sin(beta)^2
```

`phi0` and `phi` are the angles of source and receiver, from face 0. `n pi` is the open angle, 1.5 pi at a square corner. `beta` is the angle between ray and edge. `F` is the UTD transition function of Kouyoumjian and Pathak [3].

**What differs.** The four terms are the same. We even call Sionna's own `cot_times_f_utd` (`utils/electromagnetics.py` line 351). The way they are combined is not:

```text
ours, Luebbers form:  D = d1 + d2 + R0 d4 + Rn d3
stock 2.2.1:          D = R0 (d1 - d4) + Rn (d2 - d3)
                      with Rn replaced by -1 when n pi > pi + phi0
```

- Ours: `R0` is taken at the angle `phi0`, `Rn` at `n pi - phi`. This is the arrangement in ITU-R P.526-16, equation 91 [6], which follows the approach of Luebbers [2]. P.526 uses the reflection of an endless block. We use Sionna's P.2040 slab function with 0.25 m of concrete, like the walls of the scene.
- Stock: file `radio_materials/radio_material.py`, function `_diffraction_matrix`. The terms are on lines 1089-1096, the replacement of `Rn` on lines 1162-1165, the combination on lines 1167-1176. The reflections are 2 x 2 matrices there, both taken at the incoming direction (lines 1121-1132).
- Stock written for one polarisation: at a square corner with `phi0` below 90 degrees, and up to an overall sign, the stock matrix gives

```text
D = R0 (d1 - d4) + d2 - d3
```

  We checked this short form with a separate rewrite of the stock matrix in numpy. It agrees exactly for rays square to the edge, and within 2% at a 60 degree angle to the edge.

**Why we call the stock form wrong.** The `R0` part has the opposite sign from what the reflected ray needs. The bent field must cancel the jump where the reflected ray ends. That needs `+R0 d4`. The stock form has `-R0 d4`.
In a check with a metal corner (145.5 MHz, `phi0` = 40 degrees, both legs 200 m), the total field just before and after that line was, relative to the direct field at 400 m:

| Field across the edge | Before | After |
|---|---|---|
| Luebbers form | 0.493 | 0.493 |
| Stock form | 1.486 | 0.514 |

Sionna's documentation describes its form as following a heuristic by Hashimoto et al. We have not read that paper, so we cannot say whether the sign comes from the paper or from its implementation. We have not reported it to the Sionna project as part of this work.

**How large is the difference?** It goes both ways:

- Low station (roof example 8 degrees, corner example 14 degrees from the face): the stock solver was seen 1.9 to 5.6 dB too strong in shadow. The short form above reproduces those values within 0.3 dB.
- Higher angles, field across the edge (a roof line with vertical polarisation): the stock form is typically about 5 dB too weak for stations 15 to 45 degrees from the face.
- Against a full-wave solution of a concrete corner at 145.5 MHz (48 points at least 5 degrees into the shadow, station at 14 and 35 degrees): Luebbers form 1.3 dB rms, average +0.7 dB. Stock form 5.2 dB rms, average -1.5 dB. The script and data of that solution are not part of this repository.

**Polarisation.** The app assumes upright polarisation. `wedge_field` treats an edge with `|d.z| > 0.7` as upright (field along the edge, TE reflection) and every other edge as level (field across the edge, TM reflection). It does not mix the two.

## 6. Settings of the coverage solver

`RayScene.coverage` calls the patched solver like this:

| Setting | Value | Stock default |
|---|---|---|
| `los`, `refraction` | off | on |
| `diffraction` | off | off |
| `specular_reflection` | on (default) | on |
| `diffuse_reflection` | off (default) | off |
| `max_depth` | 8 below 1 GHz, 4 from 1 GHz | 3 |
| `samples_per_tx` | 5e7 quick, 8e8 dense | 1e6 |
| `measurement_surface` | Mesh that follows the ground at antenna height, two triangles per map cell | Flat plane |
| `modified_scene` | Scene with that mesh already added, kept between calls | Built on every call |

Depths are a judgement. Low frequencies still gain from many bounces. At high frequencies real walls are not smooth mirrors.
The server accepts 100 to 6000 MHz and 1e6 to 1.6e9 rays. The app sends the two values in the table ([app/js/main.js](../app/js/main.js)).

Neither the lattice nor single-material mirror reflection involves chance, so a new random seed gives the same rays. Only a different number of rays gives different ones.

## 7. Single links

`RayScene.link` lists separate rays between two stations. It uses the stock `PathSolver`, with the wedge matrix of the wall material replaced (`_fix_wedge`, below):

```text
max_depth=5, samples_per_src=4e6, refraction=False, diffraction=True, everything else default
```

Then:

1. **`_fix_wedge`**, once per program start, has already given Sionna's wedge matrix our formula, so paths that combine a bend with reflections come out right.
2. **`_bends`** solves every single bend over the visible edges. Bends below 1% of the strongest field are dropped. These replace Sionna's own single bends, which are thrown away.
3. **`_finite_wall_loss`** adds loss to the other paths, per reflection or bend:

```text
loss = max(0, -20 log10( sqrt(2) H / sqrt(wavelength d1 d2 / (d1 + d2)) ))
```

`H` is the tallest building height within two grid cells of the point, at least 3 m. `d1` and `d2` are the path lengths before and after it. Bends within 1.5 m of the roof, or above it, are not charged, because roof edges are long. Width is not checked. The separately solved single bends are not charged.

The 40 strongest paths are returned, each with loss, phase, length and metres of foliage. The phase leaves out the length of the way for every path, as Sionna does. The app adds it once, from the length ([app/js/phy.js](../app/js/phy.js), `impulse`).

## 8. How rays join the path profile

Rays carry no ground loss, no trees and no wall entry loss. The app adds those from the path-profile model ([app/js/engine.js](../app/js/engine.js)).

```text
map:   loss = min(path profile, ray loss + ground + foliage + entry loss)
link:  each ray: loss + ground + foliage along that ray + entry loss + both antenna patterns
       rays added by power, then loss = min(path profile, sum)
```

- On the map the extra terms belong to the straight or roof-bent path of the profile, not to each ray (`mixRays`).
- On links the server traces isotropic antennas. The app adds the patterns along the first and last leg (`solve`).
- Paths with two or more bends are left to the profile, which uses up to three edges (Deygout). On links, `PathSolver` also gives at most one bend per path.
- Below 100 MHz no rays are used.

## 9. The scene

**Coordinates.** Metres from the window's south-west corner: x east, y north, z up from sea level. Input positions are SVY21. The grids have row 0 in the north.

**Curved earth** (`RayScene.bow`, `RE = 8.495e6 m`, 4/3 of the earth's radius):

```text
x, y measured from the middle of the window
x' = x (1 + z / RE)
y' = y (1 + z / RE)
z' = z - (x^2 + y^2) / (2 RE)
```

Points then lie, to first order, on a sphere. A straight ray in the scene curves as a radio ray does in a standard atmosphere. The bend does not depend on the station, so one scene serves all stations. Normals are turned to match (`RayScene._lean`). `RayScene.unbow` goes back.

**Terrain.** A mesh with 20 m cells (step 1) or 40 m cells (step 2). Its material has relative permittivity 1 and conductivity 0. That gives a reflection coefficient of zero, so terrain blocks and does nothing else.

**Buildings.** Footprints with every corner, up to 200 m outside the window, because they can reflect back in. All use one material: 0.25 m of concrete.

```text
relative permittivity = 5.24
conductivity          = 0.0462 f_GHz^0.7822  S/m
```

These are the ITU-R P.2040 concrete values, listed in stock `radio_materials/itu.py` line 21 for 1 to 100 GHz. The value 0.024 in `RayScene.__init__` is only a start value. `RayScene._tune` sets the right one before each run.

## 10. Assumptions and what follows from them

1. **All buildings are smooth concrete, 0.25 m thick.** Glass, metal cladding and windows are ignored. Reflections from them will be wrong by an unknown amount.
2. **Concrete values hold below 1 GHz.** At 145 and 435 MHz they are extrapolated.
3. **Walls are perfect mirrors with no diffuse scatter.** Reflections are too strong where balconies and rough faces break them up, more so at high frequency.
4. **On maps, walls are endless mirrors within their outline.** The finite-wall correction exists only for links. Map spots reached mainly by reflection can read too strong.
5. **Ground does not reflect.** Its effect comes from the plane-earth term. The ripple of the two-ray pattern close to a station is not shown.
6. **Nothing passes through buildings.** Refraction is off. Indoor spots get the median entry loss of ITU-R P.2109 instead.
7. **At most one bend per ray path, only over building edges.** Paths over several roofs, or bent over hills, depend on the path profile alone.
8. **Bend and reflection together are missing from maps.** Links include them. Maps can miss light in side streets.
9. **Powers are added, except the direct ray and one near bend.** Maps show an average, not fading. Real signals vary by several dB within metres.
10. **Upright polarisation, and edges are either upright or level.** Slanted edges are approximate. Crossed polarisation is not modelled.
11. **An edge is seen if one of 9 points is seen.** An edge visible only through a narrow gap can be missed.
12. **Pruning drops only weak edges.** Many weak edges together can matter. This is why accuracy falls with distance, see section 11.
13. **A 4/3 earth, all the time.** Ducting, which can carry signals far beyond the horizon, is not modelled.
14. **Trees do not block rays.** Their loss is added afterward.
15. **One isotropic transmitter per run.** `aimed_rays` works for a single transmitter only.

## 11. Verification

The numbers below are copied from [WORKFLOW.md](WORKFLOW.md), dated 27 December 2026.

| Check | Result |
|---|---|
| Bent paths against a separate reference ([tests/ray_truth.py](../tests/ray_truth.py)), 4 bands | Within 0.2 dB for single bends and street canyons. Two blocks in a row read 4 dB weak |
| Bent arrivals on single links, alone and after a reflection, amplitude and phase, 4 bands (28 December 2026, version 1.0.1) | Level within 0.1 dB, phase within 5 degrees. Version 1.0.0 was up to 17 dB too weak where the station sees both faces of a corner |
| The wedge formula against a full-wave simulation, 145.5 MHz, in shadow | Within 1.3 dB rms |
| Quick / dense pass, undecided spots within 3 dB of 1.6 billion rays ([tests/rays.py](../tests/rays.py)) | Station A 87 / 97%, B 97 / 98%, C 98 / 100%, in 1.3-3.0 s / 5-10 s |
| Map against single links ([tests/ray_bias.py](../tests/ray_bias.py)), 145.5 / 2437 / 5800 MHz, spots direct or bent | Median -0.9 / -0.1 / -0.2 dB, strongest tenth under 1 dB |
| The same, spots mostly reflected | +1.6 / +1.2 / +3.0 dB, strongest tenth 10 to 18 dB. 52-54 cells each, 28 December 2026 |
| Whole island, 145.5 MHz, one 82 m transmitter, dense pass within 3 dB of the reference ([tests/far.py](../tests/far.py)) | 93% at 2-5 km, 87% at 5-10 km, 76% at 10-20 km |
| Time for that island map, quick and dense | 3.5 and 11.9 s, without scene load |

A positive value in the map-against-links rows means that the map is stronger.

**Shown by these checks**

- The code solves its own model correctly: right geometry, right shadow tests, right wedge field for simple shapes.
- The ray counts are high enough close in, and less so beyond 10 km.

**Not shown**

- That the model matches the air. No field measurement has been compared.
- That the wedge formula itself is right in the solver test. Solver and reference use the same formula. Only the full-wave comparison tests the formula, for one corner, one band and concrete.
- That the building shapes, heights and materials are right.

**Known limits**

- Mostly reflected spots read too strong on the map: about 3 dB at 5.8 GHz in the middle case, over 18 dB in one of ten.
- Two blocks in a row read about 4 dB weak with rays alone.
- Where the station sees both faces of a corner, either face may count as face 0. The formula gives slightly different fields for the two choices away from the shadow edges.

## 12. Moving to a newer Sionna version

[pyproject.toml](https://github.com/RandomAerospace/sg-radio-planner/blob/main/pyproject.toml) asks for `sionna-rt>=2.2.1`. The exact version is held by [uv.lock](https://github.com/RandomAerospace/sg-radio-planner/blob/main/uv.lock). An upgrade therefore happens only when the lock file is changed.

1. Update the lock file and install.
2. Start the planner. If it stops with "Sionna RT has changed", open the new `radio_map_solver.py`, find where rays are launched and where `solid_angle` is first set, and correct the two strings in `_load_solver`.
3. Even if the patch still fits, read the new solver. Check that `solid_angle` is still used only as the weight in `add_paths` and for diffuse reflection, and that no line between the two patched places needs the old value.
4. Compare `_diffraction_matrix` in `radio_material.py` with section 5. If the statement that joins the four terms has changed, the planner stops with the same message. If Sionna now uses the Luebbers form, remove `_fix_wedge`.
5. Check the names imported from `sionna.rt.utils`: `fibonacci_lattice`, `cot_times_f_utd`, `itu_coefficients_single_layer_slab`, `spawn_ray_to`, `wedges.WedgeGeometry`, and `scene_utils.extend_scene_with_mesh`.
6. Check that interaction codes are still 1 reflection, 2 scatter, 4 refraction, 8 diffraction, and that `Paths.a` still leaves out the path-length phase.
7. Run the diff of section 2, then `tests/ray_truth.py`, `tests/rays.py`, `tests/ray_bias.py` and `tests/far.py`, one at a time, on a machine with an NVIDIA GPU.

## 13. References

Titles, authors, dates and identifiers were checked online on 28 December 2026. For papers 2 and 3 only the bibliographic record was checked, not the full text.

1. F. Aït Aoudia, J. Hoydis, M. Nimier-David, B. Nicolet, S. Cammerer, A. Keller. "Sionna RT: Technical Report". arXiv:2504.21719, first version April 2025, third version September 2026. <https://doi.org/10.48550/arXiv.2504.21719>. Software: <https://github.com/NVlabs/sionna-rt>, version 2.2.1, licence Apache-2.0.
2. R. J. Luebbers. "Finite conductivity uniform GTD versus knife edge diffraction in prediction of propagation path loss". IEEE Transactions on Antennas and Propagation, vol. 32, no. 1, pp. 70-76, 1984. <https://doi.org/10.1109/TAP.1984.1143189>
3. R. G. Kouyoumjian, P. H. Pathak. "A uniform geometrical theory of diffraction for an edge in a perfectly conducting surface". Proceedings of the IEEE, vol. 62, no. 11, pp. 1448-1461, 1974. <https://doi.org/10.1109/PROC.1974.9651>
4. W. Jakob, S. Speierer, N. Roussel, M. Nimier-David, D. Vicini, T. Zeltner, B. Nicolet, M. Crespo, V. Leroy, Z. Zhang. "Mitsuba 3 renderer". Software, 2022. <https://mitsuba-renderer.org>, source <https://github.com/mitsuba-renderer/mitsuba3>, licence BSD 3-Clause.
5. ITU-R. Recommendation P.2040-4, "Effects of building materials and structures on radiowave propagation in the range of 1 MHz to 450 GHz", September 2025. <https://www.itu.int/rec/R-REC-P.2040/en>. We did not check the concrete values against its text, only against the table in Sionna.
6. ITU-R. Recommendation P.526-16, "Propagation by diffraction", November 2025. Section 6 covers a finitely conducting wedge. <https://www.itu.int/rec/R-REC-P.526/en>
7. ITU-R. Recommendation F.1336-5, "Reference radiation patterns of omnidirectional, sectoral and other antennas for the fixed and mobile service for use in sharing studies in the frequency range from 400 MHz to about 70 GHz", January 2019. <https://www.itu.int/rec/R-REC-F.1336/en>
8. W. Jakob, S. Speierer, N. Roussel, D. Vicini. "Dr.Jit: A Just-In-Time Compiler for Differentiable Rendering". ACM Transactions on Graphics, vol. 41, no. 4, article 124, 2022. <https://doi.org/10.1145/3528223.3530099>

Sionna's documentation also names Hashimoto et al., "Heuristic UTD Diffraction Coefficient for Three-Dimensional Dielectric Wedges". We could not verify its full bibliographic record. See the [Sionna electromagnetics primer](https://nvlabs.github.io/sionna/rt/em_primer.html).
