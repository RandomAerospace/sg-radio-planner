# SG Radio Planner

A radio coverage planner for Singapore. Place stations on a 3D map of the island and see where a link works, how well, and what blocks it.

![Coverage of a 1280 MHz data link round Boon Lay](docs/screenshot.png)

- **Bands:** HF, VHF, UHF, 1.28, 2.4 and 5.8 GHz, for voice, control links, video, Wi-Fi and DVB-S2.
- **Model:** path profiles over real terrain, 132,740 buildings (heights fused from satellite, 3D atlas and street-level photos; 37,590 photo-confirmed, 0% of solid buildings on default heights) and 455,530 mapped street and park trees plus forest canopy, combined with GPU ray tracing on a modified NVIDIA Sionna RT.
- **Also:** link budgets, error rates and throughput, antenna patterns, amateur satellite passes against your own skyline, and channel export to GNU Radio.

**The results are estimates.** No on-air measurement has been compared with the model yet. Check marginal links on air.

**Map redistribution remains unresolved.** The 1.1.0 package includes fused heights and street trees with outstanding [licence questions](docs/data-sources.md).

## Install (Windows 10 or 11, 64-bit)

1. Download `SG-Radio-Planner-Setup-1.1.0.exe` from [Releases](https://github.com/RandomAerospace/sg-radio-planner/releases).
2. The installer is unsigned. Check the download source and compare its SHA-256 with a trusted copy of the release manifest. This checks file integrity only. If you cannot verify the publisher, stop. Installation is per user and requires no administrator rights.
3. Start **SG Radio Planner** from the Start menu.

| Needed | For |
|---|---|
| NVIDIA RTX card with a current driver | Ray tracing. Without one, the app uses path profiles only and says so |
| Microsoft Edge WebView2 (part of Windows 11) | The app window |
| Internet | OneMap street tiles, satellite orbits, ionosphere readings. The map model itself is bundled |

## Privacy and offline use

**To work offline**, start the local server from the installation folder with `.\python\python.exe server.py` or from source with `uv run python server.py`. Open [the offline planner](http://localhost:8317/?offline=1) in a browser. The desktop shortcut opens the normal online view. Switching regions keeps offline mode active. Remove `offline=1` and reload to reconnect.

Offline mode uses bundled Sentinel imagery, skips satellite passes and uses a typical HF ionosphere value unless you enter one. It still uses the local server for maps, ray tracing and exports. External links you open can still connect to the internet.

**Online requests.** OneMap receives your IP address and the requested street tile coordinates, which reveal the area and zoom you view. The local server retrieves ionosphere readings from KC2G and, for satellite passes, orbits from CelesTrak and transmitter records from SatNOGS. These requests use shared feeds and omit your station details.

**Local records.** The browser saves station names, coordinates, settings and map view in site storage for the local address. The desktop app keeps its own profile in `data\desktop`. The server caches live feeds in `data\cache`. The desktop server log in `data\desktop-server.log` can include map window coordinates. GNU Radio export downloads a JSON file and saves the latest channel in `data\channel\latest.json`. Other local processes can read or replace that channel through `/api/channel` while the server runs, including in offline mode. It contains station IDs, frequency, signal levels and propagation paths.

**To remove saved data**, close the planner and stop its server. Clear the browser's site data for the planner address. In the installation folder, delete `data\desktop` to remove the desktop profile, which survives uninstall. Delete `data\channel\latest.json`, `data\desktop-server.log` and the cached feeds (`amateur.tle`, `transmitters.json`, `ionosondes.json` in `data\cache`) if present. Remove downloaded channel files separately.

## Documentation

| Page | What it covers |
|---|---|
| [How Sionna RT was modified](docs/sionna-modifications.md) | Every change, with formulas, assumptions and limits |
| [How the base map was built](docs/base-map.md) | Data, height and tree rules, assumptions, known errors |
| [CV & multi-source height model](docs/cv-height-model.md) | Multi-source LightGBM height fusion, KartaView floor-counting CNN ensemble, confirmation and accuracy |
| [Data sources](docs/data-sources.md) | Citation, version and licence of every map and live data source |
| [Radio model references](docs/rf-references.md) | Standards and papers, and the numbers that are assumptions |
| [Workflow and verification](docs/WORKFLOW.md) | Running from source, test results, weak spots |
| [Map format](docs/ISLAND.md), [GNU Radio tools](https://github.com/RandomAerospace/sg-radio-planner/blob/main/gnuradio/README.md), [Third-party software](THIRD_PARTY.md) | Reference |

The Doxygen site, with the code reference, is installed with the app (Start menu, **Documentation**) and attached to each release as a zip (`sg-radio-planner-docs-1.1.0.zip`).

## Run from source

Needs [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/RandomAerospace/sg-radio-planner
cd sg-radio-planner
uv sync
```

Unpack `sg-radio-planner-map-1.1.0.zip` from the release page into this folder, or build the map yourself as described in [base-map.md](docs/base-map.md). Then run `uv run python server.py` and open http://localhost:8317.

To build the installer and the documentation, see [packaging/build.ps1](https://github.com/RandomAerospace/sg-radio-planner/blob/main/packaging/build.ps1).

## AI token usage during development

From 27 to 29 December 2026 (Singapore time), local development logs recorded **242,407,082 tokens** across 55 sessions, including delegated work. These figures describe the work of building SG Radio Planner. They exclude the audit itself.

| Provider | Tokens | Share |
| --- | ---: | ---: |
| Claude Code | 152,398,433 | 62.9% |
| Antigravity | 62,337,941 | 25.7% |
| Codex | 27,670,708 | 11.4% |

<details>
<summary>Breakdown by model and token type</summary>

| Model | Tokens | Share |
| --- | ---: | ---: |
| claude-opus-5-6 | 124,867,460 | 51.5% |
| gemini-4-neon | 60,706,354 | 25.0% |
| gpt-6.3-astra | 27,670,708 | 11.4% |
| claude-sonnet-5-6 | 27,197,496 | 11.2% |
| gemini-4-carbon | 1,631,587 | 0.7% |
| claude-haiku-5-5 | 333,477 | 0.1% |

| Token type | Tokens | Share |
| --- | ---: | ---: |
| Uncached input excluding cache writes | 2,909,127 | 1.20% |
| Cache reads | 230,011,058 | 94.89% |
| Cache writes | 7,442,291 | 3.07% |
| Output including reasoning | 2,044,606 | 0.84% |

Cache reads accounted for 94.89% of the total. Token counts include repeated use of cached context, so they do not directly measure cost.

The audit counted each Claude and Antigravity request once and used the final cumulative counters for each Codex session. One additional Codex session had no recorded usage and was excluded.

</details>

## Licences

- **Code:** [MIT](https://github.com/RandomAerospace/sg-radio-planner/blob/main/LICENSE), except `gnuradio/blocks/wifi_phy_hier.*`, which is GPL-3.0 (generated from gr-ieee802-11 by Bastian Bloessl).
- **Building database.** © OpenStreetMap contributors, [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). GlobalBuildingAtlas LoD1 features used in height fusion carry [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). If that restriction extends to the estimates, it conflicts with the ODbL prohibition on added restrictions. Redistribution of the combined database needs clarification or compatible permission.
- **Street trees.** The map includes 455,530 trees in Singapore and 38,868 in Boon Lay from the 2021-10-22 snapshot, © Trees.sg / National Parks Board (NParks). The [mirror](https://github.com/cheeaun/sgtreesdata) states no reuse licence. Permission to redistribute these records remains unverified.

See [NOTICE.txt](https://github.com/RandomAerospace/sg-radio-planner/blob/main/NOTICE.txt) and [data sources](docs/data-sources.md) for credits and outstanding rights questions.
