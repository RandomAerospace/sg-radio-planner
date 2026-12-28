# Testing real protocols over a planned link

The planner predicts every path between two stations. These tools run real DVB-S2 and 802.11 signals through that prediction in GNU Radio and count what survives. Nothing is transmitted.

## Start (Windows)

1. Start the planner and open a link in it. The app sends the link to `http://localhost:8317/api/channel`.
2. Open a command window in the project folder.
3. Run one of these:

| Command | What it does |
|---|---|
| `gnuradio\run.cmd python gnuradio\dvbs2_link.py --best` | Finds the fastest DVB-S2 setting that gets through |
| `gnuradio\run.cmd python gnuradio\dvbs2_link.py --sweep -6 -3 0` | Loss at lower SNR |
| `gnuradio\run.cmd python gnuradio\wifi_link.py --all` | Packet loss at every 802.11a/g rate |
| `gnuradio\run.cmd` | Opens GNU Radio Companion. Open `dvbs2_planner.grc` or `wifi_planner.grc` from this folder and press Run |

Without a link from the app, add `--channel gnuradio/examples/dvbs2_town.json` or `wifi_street.json`. Those example links are invented. In Companion, change the `source` variable to `'http://localhost:8317/api/channel'` to use the link from the app; it is read when the flowgraph starts.

## The blocks (category "Radio Planner")

- **Planner channel**: complex in, complex out. Applies each path's delay, strength and phase, then adds noise for the predicted SNR. `Input power` must match your signal or the SNR is wrong. `Speed` adds fading. Use it between any transmitter and receiver.
- **DVB-S2 test source** and **DVB-S2 receiver**: MODCOD 1 to 28, normal frames, pilots on, 2 samples per symbol.
- **802.11 link meter**: counts packets sent and received.
- **WiFi PHY Hier**: the gr-ieee802-11 transceiver, generated from its own example, with smaller buffers.

## What is real and what is not

- Without motion the paths are scaled so the SNR over the bandwidth is exactly the predicted one. Echoes still change its shape. With motion the SNR is the average over fades. The planner sends no arrival angles, so each path gets a random one.
- DVB-S2 transmitting is GNU Radio's own code. The receiver is ours: header search, channel estimate, equaliser, LDPC decoding. A frame counts as good if at most as many bits are wrong as the standard's BCH code can repair; BCH itself is not run. In Companion, "good" means the LDPC parity check passes.
- There is no frequency error, clock drift, amplifier distortion or interference. Real links need a little more.
- The equaliser works for stations that stand still. With motion the receiver only follows amplitude and phase from the pilots.
- 802.11 is a/g/p at one antenna. 802.11n/ac are not covered; n's MCS 7 is tried as 64-QAM 3/4. The throughput figure adds the usual waiting time and acknowledgement (101.5 µs) for one sender, no retries.
- gr-ieee802-11 garbles the last bits of frames that end almost flush with a symbol, so the script shortens such frames by a few bytes.

## Full DVB-S2 receiver on Linux

gr-dvbs2rx has no Windows package. On Ubuntu 22.04 or later, follow https://github.com/igorauad/gr-dvbs2rx/blob/master/docs/installation.md (build from source, or its Docker image). To use the planner's link there, copy `blocks/planner_channel.py`, `blocks/planner_channel.block.yml` and a channel file, and set `PYTHONPATH` and `GRC_BLOCKS_PATH` to that folder. Not tried here.

## Installed software

Everything is in `gnuradio/.env` (delete that folder to remove it; the system is not changed). To install again:

```
micromamba create -p gnuradio/.env/gr -c conda-forge -c ryanvolz gnuradio-core gnuradio-grc gnuradio-qtgui gnuradio-ieee802_11 gnuradio-foo gnuradio-zeromq numpy scipy numba
```

## Checks

```
gnuradio\run.cmd python tests\gnuradio_channel.py
gnuradio\run.cmd python tests\gnuradio_dvbs2.py
gnuradio\run.cmd python tests\gnuradio_wifi.py
uv run python tests/gnuradio_api.py
```
