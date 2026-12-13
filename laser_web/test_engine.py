"""Dry-run checks for k40engine: builds EGV files through K40 Whisperer's pipeline, no USB.

Run: uv run python -m unittest laser_web/test_engine.py
"""
import base64
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import k40engine  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402


def png_data_url(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def square(x0, y0, s):
    return [[x0, y0], [x0 + s, y0], [x0 + s, y0 + s], [x0, y0 + s], [x0, y0]]


class DryRun(unittest.TestCase):
    def setUp(self):
        self.laser = k40engine.Laser()
        self.out = tempfile.mktemp(suffix=".egv")

    def tearDown(self):
        if os.path.exists(self.out):
            os.remove(self.out)

    def egv(self):
        with open(self.out) as f:
            text = f.read()
        self.assertTrue(text.startswith("Document type : LHYMICRO-GL file"))
        return text.split("%0%0%0%0%", 1)[1]

    def test_vector_engrave_and_cut(self):
        spec = {"x": 10, "y": 10, "width": 20, "height": 20,
                "engrave": {"speed": 20, "passes": 1, "polylines": [square(5, 5, 10)]},
                "cut": {"speed": 10, "passes": 2, "polylines": [square(0, 0, 20)]}}
        ops = self.laser.run_job(spec, dry_run_file=self.out)
        self.assertEqual(ops, "Vector_Eng-Vector_Cut")
        body = self.egv()
        self.assertTrue(body.startswith("I"))
        self.assertIn("D", body)  # laser-on moves present
        self.assertGreater(len(body), 40)

    def test_raster(self):
        img = Image.new("L", (400, 400), 255)  # 400px at 1000dpi = 10.16mm
        ImageDraw.Draw(img).ellipse((100, 100, 300, 300), fill=0)
        spec = {"x": 0, "y": 0, "width": 10.16, "height": 10.16,
                "raster": {"speed": 100, "passes": 1, "dpi": 1000, "png": png_data_url(img)}}
        self.assertEqual(self.laser.run_job(spec, dry_run_file=self.out), "Raster_Eng")
        self.assertGreater(len(self.egv()), 100)

    def test_blank_design_rejected(self):
        spec = {"x": 0, "y": 0, "width": 10, "height": 10,
                "raster": {"speed": 100, "passes": 1, "dpi": 1000,
                           "png": png_data_url(Image.new("L", (100, 100), 255))}}
        with self.assertRaises(ValueError):
            self.laser.run_job(spec, dry_run_file=self.out)

    def test_out_of_bed_rejected(self):
        spec = {"x": 320, "y": 0, "width": 20, "height": 20,
                "cut": {"speed": 10, "passes": 1, "polylines": [square(0, 0, 20)]}}
        with self.assertRaises(ValueError):
            self.laser.run_job(spec, dry_run_file=self.out)

    def test_speed_limit_rejected(self):
        spec = {"x": 0, "y": 0, "width": 20, "height": 20,
                "cut": {"speed": 500, "passes": 1, "polylines": [square(0, 0, 20)]}}
        with self.assertRaises(ValueError):
            self.laser.run_job(spec, dry_run_file=self.out)

    def test_job_returns_head_to_parked_position(self):
        class FakeK40:
            timeout = n_timeouts = 0
            def __init__(self): self.moves, self.sent = [], 0
            def rapid_move(self, dx, dy): self.moves.append((dx, dy))
            def send_data(self, data, *a, **k): self.sent += 1
        fake = FakeK40()
        self.laser.k40, self.laser.pos = fake, (100.0, 80.0)  # head parked over the disc center
        spec = {"x": 90, "y": 70, "width": 20, "height": 20,  # design centered on the head
                "cut": {"speed": 10, "passes": 1, "polylines": [square(0, 0, 20)]}}
        self.laser.run_job(spec)
        self.laser.job.join(5)
        self.assertIsNone(self.laser.error)
        self.assertEqual(fake.sent, 1)
        self.assertEqual(fake.moves, [])  # no separate rapid moves: the board cuts them short
        self.assertAlmostEqual(self.laser.pos[0], 100.0, places=1)
        self.assertAlmostEqual(self.laser.pos[1], 80.0, places=1)

    def burned_extent(self, spec, head):
        """Head positions (mils from start, K40 y up) where the EGV fires the laser; also the end point."""
        from egv import egv
        pos, burned, orig = [0, 0], [], egv.move
        def move(e, d, dist, laser_on=False, angle_dirs=None):
            for dd in ([*(angle_dirs or (e.Modal_AX, e.Modal_AY))] if d == e.ANGLE else [d]):
                pos[0] += {e.RIGHT: dist, e.LEFT: -dist}.get(dd, 0)
                pos[1] += {e.UP: dist, e.DOWN: -dist}.get(dd, 0)
            if laser_on:
                burned.append(tuple(pos))
            return orig(e, d, dist, laser_on, angle_dirs)
        egv.move = move
        try:
            eng, ops = k40engine.build_job((None, [False], lambda m: None), spec, head)
            eng.send_data(ops, output_filename=self.out)
        finally:
            egv.move = orig
        xs, ys = [p[0] for p in burned], [p[1] for p in burned]
        return (min(xs), max(xs), min(ys), max(ys)), tuple(pos)

    def test_burn_is_centered_on_head(self):
        img = Image.new("L", (200, 200), 0)  # 20 mm solid square at 254 dpi
        for op in ({"cut": {"speed": 10, "passes": 1, "polylines": [square(0, 0, 20)]}},
                   {"raster": {"speed": 100, "passes": 1, "dpi": 254, "png": png_data_url(img)}}):
            spec = {"x": 0, "y": 0, "width": 20, "height": 20, **op}
            (x0, x1, y0, y1), end = self.burned_extent(spec, head=(10, 10))
            m = 10 / 25.4 * 1000
            checks = [(x0, -m), (x1, m), (y1, m)]
            if "cut" in op:  # in raster mode the board steps y itself, so only the top edge shows here
                checks.append((y0, -m))
            for got, want in checks:
                self.assertAlmostEqual(got, want, delta=10, msg=f"{list(op)}: {(x0, x1, y0, y1)}")
            if "cut" in op:
                self.assertEqual(end, (0, 0))  # back at the head
            header = self.egv().split("S1E", 1)[0]  # the M2 board drops moves placed here
            self.assertRegex(header, r"^ICV[0-9G]*N[RLBT]*$", f"{list(op)}: move in job header")

    def test_move_needs_home(self):
        self.laser.k40 = object()  # pretend connected; pos unknown
        with self.assertRaises(RuntimeError):
            self.laser.move_to(10, 10)


class K40Api(unittest.TestCase):
    def test_engine_calls_only_real_k40_methods(self):
        import re
        src = open(k40engine.__file__).read()
        called = set(re.findall(r"\b(?:k40|k)\.(\w+)\(", src))
        self.assertIn("home_position", called)
        missing = sorted(m for m in called if not hasattr(k40engine.K40["K40_CLASS"], m))
        self.assertEqual(missing, [])


class OriginCheck(unittest.TestCase):
    def test_same_origin(self):
        from server import same_origin
        for host in ("127.0.0.1:8040", "localhost:8040", "k40.local:8040", "192.168.1.20:8040", "[::1]:8040"):
            self.assertTrue(same_origin(f"http://{host}", host), host)
        self.assertFalse(same_origin("http://evil.com:8040", "k40.local:8040"))  # cross-site
        self.assertFalse(same_origin("http://evil.com:8040", "evil.com:8040"))  # DNS rebinding


if __name__ == "__main__":
    unittest.main()
