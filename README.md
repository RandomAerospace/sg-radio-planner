# SG Radio Planner

A radio coverage planner for Singapore. Place stations on a 3D map of the island and see where a link works, how well, and what blocks it.

![Coverage of a 1280 MHz data link round Boon Lay](docs/screenshot.png)

- **Bands:** HF, VHF, UHF, 1.28, 2.4 and 5.8 GHz, for voice, control links, video, Wi-Fi and DVB-S2.
- **Model:** path profiles over real terrain, 132,740 buildings and mapped trees, combined with GPU ray tracing on a modified NVIDIA Sionna RT.
- **Also:** link budgets, error rates and throughput, antenna patterns, amateur satellite passes against your own skyline, and channel export to GNU Radio.

**The results are estimates.** No on-air measurement has been compared with the model yet. Check marginal links on air.

## Install (Windows 10 or 11, 64-bit)

1. Download `SG-Radio-Planner-Setup-1.0.1.exe` from [Releases](https://github.com/RandomAerospace/sg-radio-planner/releases).
2. Run it. It installs for your user only and needs no administrator rights. The file is not code-signed, so Windows SmartScreen may warn you: compare its SHA-256 with the one on the release page, then choose **More info**, **Run anyway**.
3. Start **SG Radio Planner** from the Start menu.

| Needed | For |
|---|---|
| NVIDIA RTX card with a current driver | Ray tracing. Without one, the app uses path profiles only and says so |
| Microsoft Edge WebView2 (part of Windows 11) | The app window |
| Internet | OneMap street tiles, satellite orbits, ionosphere readings. The map model itself is bundled |

Uninstalling keeps your saved stations in `data\desktop` inside the install folder. Delete that folder to remove them.

## Documentation

| Page | What it covers |
|---|---|
| [How Sionna RT was modified](docs/sionna-modifications.md) | Every change, with formulas, assumptions and limits |
| [How the base map was built](docs/base-map.md) | Data, height and tree rules, assumptions, known errors |
| [Data sources](docs/data-sources.md) | Citation, version and licence of every map and live data source |
| [Radio model references](docs/rf-references.md) | Standards and papers, and the numbers that are assumptions |
| [Workflow and verification](docs/WORKFLOW.md) | Running from source, test results, weak spots |
| [Map format](docs/ISLAND.md), [GNU Radio tools](gnuradio/README.md), [Third-party software](THIRD_PARTY.md) | Reference |

The Doxygen site, with the code reference, is installed with the app (Start menu, **Documentation**) and attached to each release as a zip.

## Run from source

Needs [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/RandomAerospace/sg-radio-planner
cd sg-radio-planner
uv sync
```

Unpack `sg-radio-planner-map-1.0.1.zip` from the release page into this folder, or build the map yourself as described in [base-map.md](docs/base-map.md). Then run `uv run python server.py` and open http://localhost:8317.

To build the installer and the documentation, see [packaging/build.ps1](https://github.com/RandomAerospace/sg-radio-planner/blob/main/packaging/build.ps1).

## Licences

- **Code:** [MIT](https://github.com/RandomAerospace/sg-radio-planner/blob/main/LICENSE), except `gnuradio/blocks/wifi_phy_hier.*`, which is GPL-3.0 (generated from gr-ieee802-11 by Bastian Bloessl).
- **Map:** the building database is offered under the [ODbL 1.0](https://github.com/RandomAerospace/sg-radio-planner/blob/main/licenses/odbl-1.0.txt), © OpenStreetMap contributors. Other layers keep their own terms. The credits are in [NOTICE.txt](https://github.com/RandomAerospace/sg-radio-planner/blob/main/NOTICE.txt).
- **Street trees:** the NParks tree records have no stated licence, so the released map leaves them out. Expect too little loss under roadside trees.
