import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import darjasub as ds

ROOT = Path(__file__).resolve().parents[1]


def codes(findings):
    return {finding.code for finding in findings}


class SubtitleTests(unittest.TestCase):
    def test_srt_with_bom_and_crlf(self):
        with tempfile.TemporaryDirectory() as cache:
            path = Path(cache) / "demo.srt"
            path.write_bytes(b"\xef\xbb\xbf1\r\n00:00:00,100 --> 00:00:02,200\r\n<i>Hello</i>\r\n")
            cues, issues = ds.parse(ds.read_text(path), ".srt", "en")
        self.assertEqual(issues, [])
        self.assertEqual(cues, [ds.Cue("1", 1, 100, 2200, ("Hello",))])

    def test_timing_ranges(self):
        self.assertEqual(ds.to_ms("12:59:30,028", ".srt"), 46_770_028)
        self.assertEqual(ds.to_ms("09:02.120", ".vtt"), 542_120)
        for timestamp in ("69:02.150", "10:60.123", "00:11.50", "00:11,500"):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                ds.to_ms(timestamp, ".vtt")

    def test_vtt_settings_and_metadata_and_markup(self):
        text = "WEBVTT example\n\nNOTE sample\nLine\n\nSTYLE\n::cue { color: lime }\n\nREGION\nid:main\n\nopening\n00:01.100 --> 00:02.800 region:main\n<v Speaker><b>one &amp; two</b></v>"
        cues, issues = ds.parse(text, ".vtt", "en")
        self.assertEqual(issues, [])
        self.assertEqual(cues[0], ds.Cue("opening", 12, 1100, 2800, ("one & two",)))

    def test_vtt_header_error(self):
        self.assertIn("vtt-header", codes(ds.parse("HEADER", ".vtt", "fr")[1]))
        self.assertIn("vtt-header-gap", codes(ds.parse("WEBVTT\nstart\n00:01.000 --> 00:02.000\nBonjour", ".vtt", "fr")[1]))

    def test_note_as_regular_cue_id_with_next_line_timing(self):
        cues, findings = ds.parse("WEBVTT\n\nSTYLE\n00:01.000 --> 00:02.000\nBonjour", ".vtt", "fr")
        self.assertFalse(findings)
        self.assertEqual(cues[0].ident, "STYLE")

    def test_missing_cue_gap(self):
        text = "1\n00:00:00,000 --> 00:00:02,000\nUn\n2\n00:00:02,000 --> 00:00:03,000\nDeux"
        self.assertIn("cue-gap", codes(ds.parse(text, ".srt", "fr")[1]))

    def test_bad_timing_does_not_hide_following_cue(self):
        srt = "1\n00:60:00,000 --> 00:00:12,000\nUn\n\n2\n00:00:01,000 --> 00:00:02,000\nDeux"
        cues, findings = ds.parse(srt, ".srt", "fr")
        self.assertEqual([c.ident for c in cues], ["2"])
        self.assertEqual(codes(findings), {"timing"})

    def test_duration_and_duplicate_ordinal(self):
        cues = [ds.Cue("one", 3, 2000, 2000, ("abc",)), ds.Cue("one", 7, 1000, 2500, ("",))]
        issues = codes(ds.review(cues, "en", 20, False, True))
        self.assertEqual(issues, {"duration", "duplicate-id", "out-of-order", "empty-text"})

    def test_overlap_with_long_earlier_cue(self):
        cues = [ds.Cue(None, 1, 0, 12000, ("abc",)), ds.Cue(None, 4, 4000, 5000, ("abc",)), ds.Cue(None, 7, 5100, 6000, ("abc",))]
        self.assertEqual([f.line for f in ds.review(cues, "en", 20, False, True) if f.code == "overlap"], [4, 7])
        self.assertEqual(ds.review(cues, "en", 20, False, False), [])

    def test_bidi_heuristic(self):
        mixed = ds.Cue(None, 3, 0, 5000, ("Préparation واش؟", "واش اسمها Limonade؟"))
        self.assertEqual(codes(ds.review([mixed], "arq", 20, True, True)), {"rtl-leading-latin"})
        self.assertEqual(ds.review([mixed], "en", 20, False, True), [])
        rlm = ds.Cue(None, 3, 0, 5000, ("\u200fLimonade واش؟",))
        self.assertEqual(ds.review([rlm], "arq", 20, True, True), [])
        overridden = ds.Cue(None, 3, 0, 5000, ("\u202eABC",))
        self.assertEqual(codes(ds.review([overridden], "en", 20, False, True)), {"bidi-override"})

    def test_counter_ignores_marks_and_joiners(self):
        self.assertEqual(ds.text_count("نَ\u200dعْمْ"), 3)

    def test_safe_plain_output(self):
        self.assertEqual(ds.visible("a\x1b[31m\u202e"), "a\\u001b[31m\\u202e")


class BundleTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "darjasub.py"), *args], cwd=ROOT, text=True, capture_output=True)

    def test_clean_demo_different_timings(self):
        result = self.cli("--manifest", "examples/demo/lot.json", "--track", "arq=examples/demo/arq.vtt", "--track", "fr=examples/demo/fr.vtt", "--track", "en=examples/demo/en.vtt", "--strict", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"version": "0.1.0", "tracks": {"arq": 3, "fr": 3, "en": 3}, "errors": 0, "warnings": 0, "findings": []})

    def test_missing_track_and_ids(self):
        result = self.cli("--manifest", "examples/demo/lot.json", "--track", "arq=examples/review/arq.vtt", "--track", "fr=examples/review/fr.vtt", "--format", "json")
        self.assertEqual(result.returncode, 2)
        out = json.loads(result.stdout)
        self.assertEqual((out["errors"], out["warnings"]), (3, 3))
        self.assertEqual({f["code"] for f in out["findings"]}, {"missing-track", "missing-id", "rtl-leading-latin", "overlap", "reading-speed"})

    def test_warnings_fail_only_in_strict_mode(self):
        args = ("--track", "arq=examples/review/arq.vtt", "--allow-overlap", "--format", "json")
        result = self.cli(*args, "--strict")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("overlap", result.stdout)
        self.assertEqual(self.cli(*args).returncode, 0)

    def test_standalone_srt_and_missing_input(self):
        self.assertEqual(self.cli("--track", "fr=examples/demo/fr.srt", "--strict").returncode, 0)
        self.assertEqual(self.cli("--track", "fr=does-not-exist.srt", "--format", "json").returncode, 2)

    def test_named_vtt_ids_cannot_be_assumed_in_srt(self):
        result = self.cli("--track", "fr=examples/demo/fr.srt", "--manifest", "examples/demo/lot.json", "--format", "json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("id-format", result.stdout)

    def test_out_of_order_segments_in_good_timing(self):
        with tempfile.TemporaryDirectory() as cache:
            sample = Path(cache) / "sample.vtt"
            sample.write_text("WEBVTT\n\nend\n00:00.000 --> 00:02.000\nFin\n\nstart\n00:02.000 --> 00:03.000\nDébut", encoding="utf-8")
            manifest = Path(cache) / "manifest.json"
            manifest.write_text('{"required_tracks":["fr"],"expected_ids":["start","end"]}', encoding="utf-8")
            result = self.cli("--track", f"fr={sample}", "--manifest", str(manifest), "--format", "json", "--strict")
        self.assertEqual(result.returncode, 1)
        self.assertIn("segment-order", result.stdout)

    def test_bad_arguments_fail(self):
        self.assertEqual(self.cli("--track", "fr=examples/demo/fr.srt", "--max-cps", "NaN").returncode, 2)
        self.assertEqual(self.cli("--track", "fr=one.srt", "--track", "FR=two.srt").returncode, 2)


if __name__ == "__main__":
    unittest.main()
