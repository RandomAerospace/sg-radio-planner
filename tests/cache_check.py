"""Offline feed and cache regressions. Run with python tests/cache_check.py."""
import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

NOW = datetime.datetime(2026, 12, 28, tzinfo=datetime.timezone.utc).timestamp()
TLE = (b"OSCAR 7 (AO-7)\n"
       b"1 07530U 74089B   26361.83728078 -.00000052  00000+0 -36928-4 0  9994\n"
       b"2 07530 101.9842  17.0520 0012433 121.4698  54.4370 12.53701209384784\n")
VOICE = dict(type="Transponder", status="active", norad_cat_id=7530, mode="USB",
             description="Test", uplink_low=145850000, downlink_low=29400000,
             invert=False, updated="2026-11-07T00:01:17Z")
STATION = dict(station=dict(latitude="1.35", longitude="103.8", name="Local"),
               time="2026-12-28T07:50:00+08:00", fof2=7.5)


class Response:
    status_code = 200

    def __init__(self, *chunks):
        self.chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, size):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.folder)
        self.enterContext(patch.object(server, "CACHE", self.root))
        self.enterContext(patch.object(server.time, "time", return_value=NOW))
        self.get = self.enterContext(patch.object(server.requests, "get", side_effect=AssertionError("unexpected network")))
        self.path = self.root / "ionosondes.json"

    def write(self, raw, age):
        self.path.write_bytes(raw)
        os.utime(self.path, (NOW - age, NOW - age))

    def test_fresh_cache_timezone_and_nearest(self):
        self.write(json.dumps([dict(STATION, station=dict(latitude=3, longitude=104, name="Far")), STATION]).encode(), 60)
        self.assertEqual(server.ionosphere()["age_min"], 10)
        self.assertEqual(server.ionosphere()["name"], "Local")
        self.get.assert_not_called()

    def test_failed_refresh_preserves_last_good_file(self):
        raw = json.dumps([STATION]).encode()
        self.write(raw, 3600)
        responses = [Response(b"<html>down</html>"), Response(b"[{}]"), Response(b"[]"),
                     Response(b"[", server.requests.ConnectionError()),
                     Response(b" " * server.FEED_LIMITS[self.path.name], raw)]
        self.get.side_effect = responses
        for _ in responses:
            self.assertEqual(server.ionosphere()["fof2"], 7.5)
            self.assertEqual(self.path.read_bytes(), raw)
            self.assertEqual(self.path.stat().st_mtime, NOW - 3600)

    def test_corrupt_future_and_oversize_cache_are_refreshed(self):
        raw = json.dumps([STATION]).encode()
        for content, age in ((b"broken", 1), (raw, -100), (b" " * server.FEED_LIMITS[self.path.name] + raw, 1)):
            self.write(content, age)
            self.get.side_effect = [Response(raw[:4], raw[4:])]
            self.assertEqual(server.ionosphere()["name"], "Local")
            self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.get.call_count, 3)

    def test_replace_failure_leaves_no_temporary_file(self):
        raw = json.dumps([STATION]).encode()
        self.write(raw, 3600)
        self.get.side_effect = [Response(json.dumps([dict(STATION, fof2=9)]).encode())]
        with patch.object(Path, "replace", side_effect=PermissionError()):
            self.assertEqual(server.ionosphere()["fof2"], 7.5)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), raw)

    def test_reject_invalid_readings_and_offline_without_cache(self):
        for change in [dict(fof2=float("nan")), dict(fof2=True), dict(station={}),
                       dict(time="2026-12-27T21:00:00Z"), dict(time="2026-12-28T00:01:00")]:
            with self.assertRaises(ValueError):
                server.parse_ionosondes(json.dumps([dict(STATION, **change)]).encode())
        self.get.side_effect = server.requests.ConnectionError()
        self.assertEqual(server.ionosphere(), {})
        self.assertEqual(server.satellites(), {"sats": [], "fetched": None})

    def test_satellites_join_and_validation(self):
        self.get.side_effect = [Response(TLE), Response(json.dumps([VOICE]).encode())]
        sat = server.satellites()["sats"][0]
        self.assertEqual((sat["id"], sat["trx"][0]["mode"]), (7530, "SSB"))
        for raw in [TLE[:-2], TLE.replace(b"9994", b"9995"), TLE.replace(b"2 07530", b"2 07531")]:
            with self.assertRaises(ValueError):
                server.parse_orbits(raw)
        with patch.object(server.time, "time", return_value=NOW + 15 * 86400):
            with self.assertRaises(ValueError):
                server.parse_orbits(TLE)
        for change in [dict(mode="CW"), dict(uplink_low="bad"), dict(downlink_high=float("inf")),
                       dict(updated="bad"), dict(description=["bad"]), dict(status="inactive")]:
            with self.assertRaises(ValueError):
                server.parse_transmitters(json.dumps([dict(VOICE, **change)]).encode())


if __name__ == "__main__":
    unittest.main()
