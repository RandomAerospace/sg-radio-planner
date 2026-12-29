# Third-party components

What the Windows installer ships besides the project's own code (MIT), with versions, licences and jobs. Checked 2026-12-28 against the installed licence files, the staged Python folder and the upstream projects. "Not verified" marks what could not be checked. The list was made from the staged build folder, not from a finished installer: check it again after any change to the packaging.

See [data sources](docs/data-sources.md) for map and live service terms. Redistribution of the v1.1.0 map remains unresolved. GlobalBuildingAtlas LoD1 (CC BY-NC 4.0) supplies features for the OSM-derived building database (ODbL 1.0). A non-commercial restriction on that database would conflict with the ODbL. The tree mirror credits © Trees.sg / National Parks Board (NParks) without stating a reuse licence.

## 1. Python runtime

| Component | Version | Copyright | Licence (SPDX) | URL | Job here |
|---|---|---|---|---|---|
| CPython | 3.12.16 | Python Software Foundation and earlier holders | PSF-2.0 (with the older CNRI, CWI and BeOpen terms) | https://www.python.org/ | Runs the server, ray tracer and desktop window |
| python-build-standalone (the CPython build) | 20261201 | Astral | MPL-2.0 for the build scripts; the parts below keep their own licences | https://github.com/astral-sh/python-build-standalone | Relocatable CPython used in the installer |
| OpenSSL | 3.5.10 | The OpenSSL Authors | Apache-2.0 | https://www.openssl.org/ | HTTPS |
| SQLite | 3.54.1 | none claimed | blessing (public domain) | https://sqlite.org/ | `sqlite3` module |
| libffi | 8 (DLL name) | Anthony Green, Red Hat and others | MIT | https://github.com/libffi/libffi | `ctypes` |
| zlib | 1.3.1 | Jean-loup Gailly, Mark Adler | Zlib | https://zlib.net/ | Compression |
| liblzma (XZ Utils) | not verified | XZ Utils authors | 0BSD (older releases: public domain) | https://tukaani.org/xz/ | `lzma` module |
| bzip2 | 1.0.8 | Julian Seward | bzip2-1.0.6 | https://sourceware.org/bzip2/ | `bz2` module |
| Expat, libmpdec (inside CPython) | not verified | Expat maintainers; Stefan Krah | MIT; BSD-2-Clause | https://github.com/libexpat/libexpat , https://www.bytereef.org/mpdecimal/ | XML and decimal numbers |
| Microsoft Visual C++ runtime (`vcruntime140*.dll`) | 14.44 | Microsoft | Proprietary, redistributable (terms in CPython's `LICENSE.txt`) | https://visualstudio.microsoft.com/ | C runtime |

## 2. Python packages

These are the packages in the installer.

| Package | Version | Copyright holder | Licence (SPDX) | URL | Job here |
|---|---|---|---|---|---|
| asttokens | 3.0.2 | Dmitry Sagalovskiy, Grist Labs | Apache-2.0 | https://github.com/gristlabs/asttokens | Used by IPython |
| bottle | 0.13.5 | Marcel Hellkamp | MIT | https://bottlepy.org/ | Used by pywebview |
| certifi | 2026.11.20 | certifi authors; certificate list from Mozilla | MPL-2.0 | https://github.com/certifi/python-certifi | Root certificates for downloads |
| cffi | 2.1.1 | Armin Rigo, Maciej Fijalkowski and others | MIT-0 | https://github.com/python-cffi/cffi | Used by clr_loader |
| charset-normalizer | 3.5.3 | Ahmed R. TAHRI | MIT | https://github.com/jawah/charset_normalizer | Used by requests |
| clr_loader ¹ | 0.3.1 | Benedikt Reinartz | MIT | https://github.com/pythonnet/clr-loader | Loads .NET for the window |
| colorama ¹ | 0.4.6 | Jonathan Hartley | BSD-3-Clause | https://github.com/tartley/colorama | Used by IPython |
| comm | 0.2.3 | Jupyter contributors | BSD-3-Clause | https://github.com/ipython/comm | Used by ipywidgets |
| contourpy | 1.4.0 | ContourPy developers | BSD-3-Clause | https://github.com/contourpy/contourpy | Used by matplotlib |
| cycler | 0.12.1 | matplotlib project | BSD-3-Clause | https://github.com/matplotlib/cycler | Used by matplotlib |
| drjit ¹ | 1.5.0 | Wenzel Jakob | BSD-3-Clause | https://github.com/mitsuba-renderer/drjit | GPU maths for the ray tracer |
| executing | 2.3.0 | Alex Hall | MIT | https://github.com/alexmojaki/executing | Used by IPython |
| fonttools | 4.69.1 | Just van Rossum and others | MIT (other parts in `LICENSE.external`) | https://github.com/fonttools/fonttools | Used by matplotlib |
| idna | 3.22 | Kim Davies and contributors | BSD-3-Clause | https://github.com/kjd/idna | Used by requests |
| importlib_resources | 7.1.0 | Barry Warsaw, Jason R. Coombs and contributors | Apache-2.0 | https://github.com/python/importlib_resources | Used by Sionna RT |
| ipydatawidgets | 4.3.5 | Project Jupyter | BSD-3-Clause | https://github.com/vidartf/ipydatawidgets | Used by pythreejs |
| ipython | 9.19.1 | IPython development team; Fernando Perez and others | BSD-3-Clause | https://ipython.org/ | Used by ipywidgets |
| ipython-pygments-lexers | 1.2.0 | IPython development team | BSD-3-Clause | https://github.com/ipython/ipython-pygments-lexers | Used by IPython |
| ipywidgets | 8.1.9 | Project Jupyter contributors | BSD-3-Clause | https://github.com/jupyter-widgets/ipywidgets | Required by Sionna RT |
| jedi | 0.20.2 | David Halter and others | MIT | https://github.com/davidhalter/jedi | Used by IPython |
| jupyterlab_widgets | 3.0.17 | Project Jupyter contributors | BSD-3-Clause | https://github.com/jupyter-widgets/ipywidgets | Used by ipywidgets |
| kiwisolver | 1.5.1 | Nucleic development team | BSD-3-Clause | https://github.com/nucleic/kiwi | Used by matplotlib |
| matplotlib | 3.11.2 | Matplotlib development team; John D. Hunter | PSF-2.0-style Matplotlib licence | https://matplotlib.org/ | Required by Sionna RT |
| matplotlib-inline | 0.2.2 | IPython development team | BSD-3-Clause | https://github.com/ipython/matplotlib-inline | Used by IPython |
| mitsuba ¹ | 3.9.1 | Wenzel Jakob | BSD-3-Clause | https://github.com/mitsuba-renderer/mitsuba3 | Ray tracing core |
| numpy | 2.5.5 | NumPy developers | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | https://numpy.org/ | Arrays everywhere |
| packaging | 26.4 | Donald Stufft and contributors | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging | Used by matplotlib |
| parso | 0.8.8 | David Halter and others | MIT (parts PSF-2.0) | https://github.com/davidhalter/parso | Used by jedi |
| pillow | 13.0.0 | Secret Labs, Fredrik Lundh, Jeffrey A. Clark and contributors | MIT-CMU | https://python-pillow.org/ | Images |
| prompt_toolkit ¹ | 3.0.53 | Jonathan Slenders | BSD-3-Clause | https://github.com/prompt-toolkit/python-prompt-toolkit | Used by IPython |
| proxy_tools | 0.1.0 | Jonathan Tushman; adapted from Werkzeug (Armin Ronacher) | MIT per package metadata; source header says BSD ² | https://github.com/jtushman/proxy_tools | Used by pywebview |
| psutil | 7.2.2 | Jay Loden, Dave Daeschler, Giampaolo Rodola | BSD-3-Clause | https://github.com/giampaolo/psutil | Used by IPython |
| pure_eval | 0.2.4 | Alex Hall | MIT | https://github.com/alexmojaki/pure_eval | Used by IPython |
| pycparser | 3.12 | Eli Bendersky | BSD-3-Clause | https://github.com/eliben/pycparser | Used by cffi |
| Pygments | 2.21.1 | Pygments authors | BSD-2-Clause | https://pygments.org/ | Used by IPython |
| pyparsing | 3.3.4 | Paul McGuire | MIT | https://github.com/pyparsing/pyparsing | Used by matplotlib and rasterio |
| python-dateutil | 4.0.0 | Gustavo Niemeyer, Paul Ganssle, contributors | BSD-3-Clause | https://github.com/dateutil/dateutil | Used by matplotlib |
| pythonnet ¹ | 3.2.1 | Python.NET contributors | MIT | https://github.com/pythonnet/pythonnet | Window on WebView2 |
| pythreejs | 2.4.2 | Jason Grout, PyThreejs development team | BSD-3-Clause | https://github.com/jupyter-widgets/pythreejs | Required by Sionna RT |
| pywebview | 6.2.1 | Roman Sirokov | BSD-3-Clause | https://pywebview.flowrl.com/ | Desktop window |
| requests | 2.34.2 | Kenneth Reitz | Apache-2.0 (has a `NOTICE`) | https://requests.readthedocs.io/ | Downloads |
| scipy | 1.18.1 | Enthought; SciPy developers | BSD-3-Clause (bundled parts in its licence file) | https://scipy.org/ | Numerics |
| sionna-rt | 2.2.1 | NVIDIA Corporation and affiliates | Apache-2.0 | https://github.com/NVlabs/sionna-rt | GPU ray tracing (`raytrace.py` patches its solver on the user's machine) |
| stack-data | 0.6.3 | Alex Hall | MIT | https://github.com/alexmojaki/stack_data | Used by IPython |
| traitlets | 5.16.1 | IPython development team | BSD-3-Clause | https://github.com/ipython/traitlets | Used by ipywidgets |
| traittypes | 0.2.3 | IPython development team | BSD-3-Clause | https://github.com/jupyter-widgets/traittypes | Used by ipydatawidgets |
| typing_extensions | 4.16.0 | Python Software Foundation | PSF-2.0 | https://github.com/python/typing_extensions | Typing helpers |
| tzdata | 2026.6 | Python Software Foundation; Paul Ganssle and others | Apache-2.0 | https://github.com/python/tzdata | Time zones |
| urllib3 | 2.8.1 | Andrey Petrov and contributors | MIT | https://github.com/urllib3/urllib3 | Used by requests |
| wcwidth | 0.9.6 | Jeff Quast | MIT | https://github.com/jquast/wcwidth | Used by prompt_toolkit |
| widgetsnbextension | 4.0.16 | Project Jupyter contributors | BSD-3-Clause | https://github.com/jupyter-widgets/ipywidgets | Used by ipywidgets |

¹ Package metadata has no SPDX or `License` field (some have only a classifier); the licence was read from the licence file in the package.
² The package has no licence file. Include both the MIT text and Werkzeug's BSD-3-Clause text.

## 3. Binary libraries inside the Python packages

Versions come from the DLLs' version resources or the library itself. "nv" = version not verified.

### Other wheels

| Package | Library | Version | Licence (SPDX) | Licence text in wheel |
|---|---|---|---|---|
| numpy | OpenBLAS (with LAPACK) | 0.3.34 | BSD-3-Clause; GCC runtime inside is GPL-3.0-or-later WITH GCC-exception-3.1 | yes |
| scipy | OpenBLAS (with LAPACK) | 0.3.31.dev | same as above | yes |
| numpy | MSVC runtime | 14.40 | Proprietary, redistributable | not verified |
| pillow | brotli, FreeType (FTL), HarfBuzz, Little CMS, libavif, libjpeg-turbo, libpng, libwebp, OpenJPEG, libtiff, XZ, zlib-ng | as listed in its licence file | permissive | yes |
| matplotlib | FreeType (FTL), HarfBuzz, libraqm, SheenBidi, Qhull, DejaVu, STIX, BaKoMa, AMS and other fonts | as listed in its licence files | permissive font and library licences | yes |
| pywebview | Microsoft Edge WebView2 SDK (`Microsoft.Web.WebView2.*.dll`, `WebView2Loader.dll`) | 1.0.3856.49 | BSD-3-Clause (Microsoft) | **no** |
| pywebview | `WebBrowserInterop.*.dll`, `pywebview-android.jar` | nv | BSD-3-Clause (pywebview; origin not verified) | covered by pywebview's licence |
| mitsuba | Embree | 3.13.4 | Apache-2.0 | **no** |
| mitsuba | OpenEXR, IlmBase, Imath | nv | BSD-3-Clause | **no** |
| mitsuba | libjpeg-turbo | 3.1.4 | IJG AND BSD-3-Clause | **no** |
| mitsuba | libpng | nv | libpng-2.0 | **no** |
| mitsuba | zlib | 1.2.11 | Zlib | **no** |
| mitsuba | pugixml | nv | MIT | **no** |
| drjit | zlib | 1.2.11 | Zlib | **no** |
| drjit, mitsuba | nanothread, nanobind, struct-jit and other code compiled into the DLLs | nv | BSD-style (the full list is not verified) | **no** |

The WebView2 Runtime itself comes with Windows or is installed separately; it is not listed here as shipped. NVIDIA OptiX and LLVM are **not** in the wheels: Dr.Jit loads OptiX from the user's NVIDIA driver (and LLVM only if the user has it). Ray tracing therefore depends on NVIDIA's proprietary driver.

### Source installs only, not in the installer

The server and the ray tracer do not use these. They are needed to rebuild the map (`uv sync`) or to re-run the height-fusion and street-level CV pipelines, and come from PyPI.
rasterio and shapely bring LGPL libraries (GEOS, and in rasterio also libiconv, SpatiaLite and FreeXL).

| Package | Version | Copyright holder | Licence (SPDX) | URL | Job here |
|---|---|---|---|---|---|
| affine | 3.0.1 | Sean C. Gillies | BSD-3-Clause | https://github.com/rasterio/affine | Raster coordinate transforms |
| attrs | 26.1.0 | Hynek Schlawack and contributors | MIT | https://www.attrs.org/ | Used by rasterio |
| click | 8.5.1 | Pallets | BSD-3-Clause | https://github.com/pallets/click | Used by rasterio |
| duckdb | >=2.0.1 (`dev` group) | Stichting DuckDB Foundation | MIT | https://duckdb.org/ | Queries remote Parquet files for GlobalBuildingAtlas LoD1 and Overture Maps (`pipeline/fetch_heights.py`) |
| pyproj | 3.8.0 | Jeffrey Whitaker and contributors | MIT | https://github.com/pyproj4/pyproj | Map projections |
| rasterio | 1.5.2 | Mapbox; Sean Gillies and contributors | BSD-3-Clause | https://github.com/rasterio/rasterio | Reads and writes rasters |
| shapely | 2.2.0 | Sean C. Gillies, Casper van der Wel, contributors | BSD-3-Clause | https://github.com/shapely/shapely | Building geometry |

#### Optional height-fusion and CV training environment (source only, not shipped)

Installed only in a separate Python environment when retraining or re-running `pipeline/height_fusion.py` or `pipeline/cv_levels.py` (pre-computed fused/confirmed heights ship in `pipeline/heights_cv_*.json.gz` and the bundled map). Neither the installer nor `uv sync` installs these packages; CUDA-enabled PyTorch wheels also bundle proprietary NVIDIA CUDA/cuDNN runtime libraries on the training machine.

| Package | Version | Copyright holder | Licence (SPDX) | URL | Job here |
|---|---|---|---|---|---|
| lightgbm | not pinned | Microsoft Corporation | MIT | https://github.com/microsoft/LightGBM | Multi-source height-fusion GBDT (`pipeline/height_fusion.py`) |
| scikit-learn | not pinned | scikit-learn developers | BSD-3-Clause | https://scikit-learn.org/ | Stratified spatial-block cross-validation (`pipeline/height_fusion.py`) |
| torch | not pinned | PyTorch contributors / Meta Platforms, Inc. | BSD-3-Clause | https://pytorch.org/ | GPU training and inference for street-level floor counting (`pipeline/cv_levels.py`) |
| torchvision | not pinned | PyTorch contributors / Meta Platforms, Inc. | BSD-3-Clause | https://github.com/pytorch/vision | `ConvNeXt-Tiny` and `ResNet-34` backbones and transforms (`pipeline/cv_levels.py`) |
| tqdm | not pinned | Casper da Costa-Luis and contributors | MPL-2.0 AND MIT | https://github.com/tqdm/tqdm | Progress bars during CV training and inference (`pipeline/cv_levels.py`) |

Also removed from the installed Python: pip, Tcl/Tk, the Jupyter widget bundles and Sionna RT's example scenes.

## 4. Browser libraries and fonts (`app/vendor`)

| Component | Version | Copyright holder | Licence (SPDX) | URL | Job here | Notice kept in file |
|---|---|---|---|---|---|---|
| MapLibre GL JS (`.js`, `.css`) | 5.24.2 | MapLibre contributors; parts Mapbox, Evan Wallace, Mike Bostock and others | BSD-3-Clause (parts MIT and others) | https://github.com/maplibre/maplibre-gl-js | The map | Link only in the `.js`; none in the `.css` |
| deck.gl (standalone bundle) | 9.4.3 (luma.gl 9.4.2) | vis.gl contributors | MIT | https://github.com/visgl/deck.gl | 3D and data layers | Only `long` (Apache-2.0) and `ieee754` (BSD-3-Clause) |
| Libraries inside the deck.gl bundle | from deck.gl 9.4.3's dependencies | their authors | MIT (loaders.gl, luma.gl, math.gl, probe.gl, gl-matrix and others), ISC (earcut, d3, martini), BSD (d3-hexbin, pbf, tiny-sdf), Apache-2.0 (h3-js, a5-js, draco3d, apache-arrow, long) | https://github.com/visgl/deck.gl | Used by deck.gl | No. The exact set in the minified file is not verified |
| satellite.js | 5.0.0 | Shashwat Kandadai, UCSC Jack Baskin School of Engineering | MIT | https://github.com/shashwatak/satellite-js | Satellite orbits (SGP4) | Short header, no full text |
| Barlow 400, 500, 600 (WOFF2) | not verified | The Barlow Project Authors (2017) | OFL-1.1 | https://github.com/jpt/barlow | Interface font | Not checked (compressed font tables) |

**Wi-Fi error tables.** `app/js/phy-tables.js` holds packet-loss points (SNR, loss) for eight Wi-Fi rates, taken from `error-rate-tables.cc` of [ns-3](https://gitlab.com/nsnam/ns-3-dev), a GPL-2.0-only project. Only the numbers are used, no code. `data/phy/tables.json` holds figures from ETSI EN 302 307-1 and the other sources listed in `data/phy/sources.md`.

## 5. Sound clip

`app/media/voice.wav` (16 kHz, mono) is a synthetic voice. It was made with [Piper](https://github.com/OHF-Voice/piper1-gpl) and the voice `en_US-ljspeech-medium` from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices). Its model card gives the training data as the [LJ Speech Dataset](https://keithito.com/LJ-Speech-Dataset/), public domain. Neither Piper nor the voice model is shipped. The app plays the clip with added noise for the Listen button.

## 6. Needed by the optional GNU Radio scripts, not shipped

| Component | Version tested against | Copyright holder | Licence (SPDX) | URL |
|---|---|---|---|---|
| GNU Radio | 3.10.12.0 | Free Software Foundation and contributors | GPL-3.0-or-later | https://www.gnuradio.org/ |
| gr-ieee802-11 | conda `0.0.0.20260519` | Bastian Bloessl and contributors | GPL-3.0-or-later | https://github.com/bastibl/gr-ieee802-11 |
| gr-foo | conda `0.0.0.20250304` | Bastian Bloessl and contributors | GPL-3.0-or-later | https://github.com/bastibl/gr-foo |

**`gnuradio/blocks/wifi_phy_hier.py`** (and its `.block.yml`) *is* in the project. GNU Radio Companion 3.10.12.0 generated it from `examples/wifi_phy_hier.grc` of gr-ieee802-11 (branch `maint-3.10`), with smaller buffers. It is GPL-3.0, not MIT. Keep its `SPDX-License-Identifier` line, ship the GPL-3.0 text with it, credit Bastian Bloessl, and say that it was changed. The scripts that import GNU Radio and this block form a GPL program when run together; their own MIT terms are compatible with that.

## 7. Build tools

| Tool | Version | Copyright holder | Licence | URL | Job here |
|---|---|---|---|---|---|
| Inno Setup | 6.7.3 | Jordan Russell, Martijn Laan | Inno Setup License (permissive; keep notices). The authors ask commercial users to buy a licence, and say it is not strictly required | https://jrsoftware.org/isinfo.php | Builds the installer; its setup code is part of the installer file |
| Doxygen | 1.18.0 | Dimitri van Heesch | GPL-2.0 (the tool; documentation it generates is not covered by it) | https://www.doxygen.nl/ | Builds the code documentation; not shipped |

If the generated HTML documentation is shipped or published, its bundled scripts (such as jQuery, MIT) keep their own notices.

## 8. Licence texts

- `LICENSE` (MIT, this project) and the `licenses` folder: MapLibre, deck.gl, satellite.js, Barlow, WebView2 SDK, Mitsuba 3, Dr.Jit, nanobind, nanothread, Embree, OpenEXR, libjpeg-turbo, libpng, pugixml, zlib, OpenSSL, libffi, XZ, Apache-2.0, BSD-3-Clause, GPL-3.0, ODbL, CC BY 4.0, CC BY-NC 4.0 (`cc-by-nc-4.0.txt`, for GlobalBuildingAtlas LoD1 height features in the v1.1.0 map) and CC BY-SA 4.0.
- `python/LICENSE.txt`: CPython. Every Python package keeps its own licence files in `python/Lib/site-packages/*.dist-info`.
- proxy_tools states MIT and BSD in its metadata and ships no licence file. None was found upstream.
- certifi is under MPL-2.0. Its source is at https://github.com/certifi/python-certifi.
- Portions of this software are copyright The FreeType Project (www.freetype.org). All rights reserved.
- This software is based in part on the work of the Independent JPEG Group.
