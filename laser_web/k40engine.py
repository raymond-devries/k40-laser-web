"""Laser control for the web UI, built on K40 Whisperer's own job pipeline.

K40 Whisperer keeps its raster scanning, cut ordering and EGV generation inside its
Tk Application class. We load that class without starting the GUI and subclass it with
plain settings in place of Tk variables, so the bytes sent to the laser are produced by
the original, field-tested code paths (make_raster_coords, optimize_paths, send_data).
"""
import base64
import io
import os
import sys
import threading

K40_SRC = os.environ.get("K40_SRC") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "vendor", "K40_Whisperer-0.71_src")
K40_SRC = os.path.abspath(K40_SRC)
MM_PER_IN = 25.4

# Hard limits enforced server-side, whatever the browser sends.
MAX_SPEED = {"raster": 400.0, "engrave": 100.0, "cut": 50.0}  # mm/s
MAX_PASSES = 10


def _load_k40():
    """Exec k40_whisperer.py up to where it builds the Tk window; return its namespace."""
    if not os.path.isfile(os.path.join(K40_SRC, "k40_whisperer.py")):
        if os.environ.get("K40_SRC"):
            raise SystemExit(f"K40 Whisperer source not found in K40_SRC={K40_SRC}")
        import fetch_k40whisperer  # first run: download the pinned source into vendor/
        fetch_k40whisperer.main()
    if K40_SRC not in sys.path:
        sys.path.insert(0, K40_SRC)
    with open(os.path.join(K40_SRC, "k40_whisperer.py"), newline="") as f:
        src = f.read()
    cut = src.find("\nroot = Tk()")
    if cut < 0:
        raise RuntimeError("Unexpected k40_whisperer.py layout: no 'root = Tk()' line")
    ns = {"__name__": "k40_whisperer_core", "__file__": os.path.join(K40_SRC, "k40_whisperer.py")}
    exec(compile(src[:cut], ns["__file__"], "exec"), ns)
    return ns


K40 = _load_k40()


class V:
    """Stand-in for a Tk variable."""
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _Null:
    """Absorbs GUI calls (statusbar.configure, master.update, ...)."""
    def __getattr__(self, name):
        return lambda *a, **k: None


class Engine(K40["Application"]):
    """One laser job: K40 Whisperer's Application minus the GUI."""

    def __init__(self, k40, stop, on_status, design_w_mm, design_h_mm, settings):
        # Deliberately not calling Application/Frame __init__: no Tk.
        self.k40 = k40
        self.stop = stop
        self._on_status = on_status
        self.statusMessage = V("")
        self.statusbar = self.master = _Null()
        self.display_power = False
        self.GUI_Disabled = False
        self.input_dpi = 1000.0
        self.Design_bounds = (0.0, design_w_mm / MM_PER_IN, 0.0, design_h_mm / MM_PER_IN)
        self.VcutData, self.VengData, self.RengData, self.GcodeData = (K40["ECoord"]() for _ in range(4))
        self.trace_coords = []
        defaults = dict(
            # rotary=1 with LaserRscale 1.0 only changes how rapids are sent: as laser-off feed moves inside
            # the job (rapid_feed mm/s) instead of a move in the job header, which this M2 board drops
            # (burns started at the head instead of moving out to the design first).
            units="mm", board_name="LASER-M2", inputCSYS=0, HomeUR=0, rotary=1, rapid_feed="50",
            mirror=0, rotate=0, negate=0, halftone=0, ht_size=500, engraveUP=0, inside_first=1,
            LaserXscale="1.000", LaserYscale="1.000", LaserRscale="1.000", rast_step="0.002",
            Reng_feed="100", Veng_feed="20", Vcut_feed="10", trace_speed="50", trace_w_laser=0,
            Reng_passes="1", Veng_passes="1", Vcut_passes="1", Gcde_passes="1",
            pre_pr_crc=1, t_timeout="200", n_timeouts="30", wait=1,
        )
        defaults.update(settings)
        for k, v in defaults.items():
            setattr(self, k, V(v))

    def update_gui(self, message=None, bgcolor="white"):
        if message is not None:
            self._on_status(message)
        return True

    def menu_View_Refresh(self, *a, **k):
        pass


def _capture_errors():
    """K40 Whisperer reports job failures through message_box; route them to us."""
    errors = []
    K40["message_box"] = lambda title, msg: errors.append(f"{title} {msg}".strip())
    K40["debug_message"] = lambda msg: None
    return errors


def mm_polylines_to_ecoords(polylines, design_h_mm):
    """Browser polylines (mm, y down, design frame) -> K40 ecoords (inches, y up, loop ids)."""
    ecoords = []
    for loop, line in enumerate(polylines, start=1):
        if len(line) < 2:
            continue
        for x, y in line:
            ecoords.append([x / MM_PER_IN, (design_h_mm - y) / MM_PER_IN, loop])
    return ecoords


def _num(spec, key, lo, hi):
    v = float(spec[key])
    if not (lo <= v <= hi):
        raise ValueError(f"{key}={v} outside {lo}..{hi}")
    return v


def _start_at_head(coord_lists, head):
    """Re-origin job coords on the parked head, (dx, dy) mm from the design's top-left, y down.

    The EGV then starts by moving from the head to the design and ends by returning to it,
    in one data stream. A separate rapid move just before the job gets cut short: the board
    reports no move-complete status to wait for (it answers OK throughout)."""
    dx, dy = -head[0] / MM_PER_IN, head[1] / MM_PER_IN  # K40 y is up-positive
    for coords in coord_lists:
        for e in coords:
            e[0] += dx
            e[1] += dy


def build_job(engine_args, spec, head=(0.0, 0.0)):
    """Validate a job spec and load it into an Engine. Returns (engine, op_string).
    head: where the job starts, in mm from the design's top-left (y down)."""
    w, h = float(spec["width"]), float(spec["height"])
    settings, ops = {}, []
    from PIL import Image

    if spec.get("raster"):
        r = spec["raster"]
        settings["Reng_feed"] = str(_num(r, "speed", 1, MAX_SPEED["raster"]))
        settings["Reng_passes"] = str(int(_num(r, "passes", 1, MAX_PASSES)))
        if "step_mm" in r:
            settings["rast_step"] = str(_num(r, "step_mm", 0.025, 1.0) / MM_PER_IN)
    for key, feed, passes in (("engrave", "Veng_feed", "Veng_passes"), ("cut", "Vcut_feed", "Vcut_passes")):
        if spec.get(key):
            settings[feed] = str(_num(spec[key], "speed", 1, MAX_SPEED[key]))
            settings[passes] = str(int(_num(spec[key], "passes", 1, MAX_PASSES)))

    eng = Engine(*engine_args, design_w_mm=w, design_h_mm=h, settings=settings)

    if spec.get("raster"):
        r = spec["raster"]
        png = base64.b64decode(r["png"].split(",", 1)[-1])
        img = Image.open(io.BytesIO(png))
        img.load()
        eng.input_dpi = _num(r, "dpi", 50, 2000)
        eng.RengData.set_image(img.convert("L"))
        eng.make_raster_coords()
        if eng.RengData.ecoords:
            ops.append("Raster_Eng")
    if spec.get("engrave") and spec["engrave"].get("polylines"):
        eng.VengData.set_ecoords(mm_polylines_to_ecoords(spec["engrave"]["polylines"], h))
        ops.append("Vector_Eng")
    if spec.get("cut") and spec["cut"].get("polylines"):
        eng.VcutData.set_ecoords(mm_polylines_to_ecoords(spec["cut"]["polylines"], h))
        ops.append("Vector_Cut")
    if not ops:
        raise ValueError("Nothing to do: the design has no raster, engrave or cut content")
    _start_at_head([eng.RengData.ecoords, eng.VengData.ecoords, eng.VcutData.ecoords], head)
    return eng, "-".join(ops)


class Laser:
    """Owns the USB connection and the head position. All USB access goes through self.lock."""

    def __init__(self):
        self.k40 = None
        self.lock = threading.Lock()
        self.stop = [False]
        self.job = None
        self.pos = None  # (x_mm, y_mm) from home, y down; None = unknown (needs Home)
        self.message = "Not connected"
        self.error = None
        self.bed = (300.0, 200.0)  # stock K40 working area

    # --- status -------------------------------------------------------------
    def status(self):
        return {
            "connected": self.k40 is not None,
            "busy": self.busy(),
            "pos": self.pos,
            "message": self.message,
            "error": self.error,
            "bed": self.bed,
        }

    def busy(self):
        return self.job is not None and self.job.is_alive()

    def _set_status(self, msg):
        self.message = msg

    def _need_idle(self):
        if self.k40 is None:
            raise RuntimeError("Laser not connected")
        if self.busy():
            raise RuntimeError("A job is running")

    # --- machine commands --------------------------------------------------
    def connect(self):
        if self.busy():
            raise RuntimeError("A job is running")
        with self.lock:
            if self.k40 is not None:
                try:
                    self.k40.release_usb()
                except Exception:
                    pass
            self.k40 = None
            k = K40["K40_CLASS"]()
            k.initialize_device()
            if k.say_hello() is None:
                k.release_usb()
                raise RuntimeError("Laser found but not responding")
            self.k40 = k
            k.home_position()
            self.pos = (0.0, 0.0)
        self.error = None
        self.message = "Connected and homed"

    def disconnect(self):
        if self.busy():
            raise RuntimeError("A job is running")
        with self.lock:
            if self.k40 is not None:
                try:
                    self.k40.release_usb()
                except Exception:
                    pass
            self.k40 = None
            self.pos = None
        self.message = "Disconnected"

    def home(self):
        self._need_idle()
        with self.lock:
            self.k40.home_position()
            self.pos = (0.0, 0.0)
        self.message = "Homed"

    def unlock(self):
        self._need_idle()
        with self.lock:
            self.k40.unlock_rail()
            self.pos = None  # head can now be pushed by hand
        self.message = "Rail unlocked: Home before moving or running a job"

    def _check_in_bed(self, x, y, w=0.0, h=0.0):
        bw, bh = self.bed
        eps = 1e-6
        if x < -eps or y < -eps or x + w > bw + eps or y + h > bh + eps:
            raise ValueError(f"Outside the bed ({bw:g} x {bh:g} mm): x={x:.2f} y={y:.2f} w={w:.2f} h={h:.2f}")

    def _rapid_to(self, x, y):
        """Rapid move (laser off) to absolute bed position. Caller holds lock."""
        if self.pos is None:
            raise RuntimeError("Head position unknown: Home first")
        self._check_in_bed(x, y)
        dx = round((x - self.pos[0]) / MM_PER_IN * 1000.0)
        dy = round((y - self.pos[1]) / MM_PER_IN * 1000.0)
        if dx or dy:
            self.k40.rapid_move(dx, -dy)  # K40 y is up-positive
        self.pos = (self.pos[0] + dx * MM_PER_IN / 1000.0, self.pos[1] + dy * MM_PER_IN / 1000.0)

    def move_to(self, x, y):
        self._need_idle()
        with self.lock:
            self._rapid_to(float(x), float(y))
        self.message = f"Head at {self.pos[0]:.1f}, {self.pos[1]:.1f} mm"

    def set_bed(self, w, h):
        w, h = float(w), float(h)
        if not (50 <= w <= 1000 and 50 <= h <= 1000):
            raise ValueError("Bed size must be 50..1000 mm")
        self.bed = (w, h)

    def request_stop(self):
        self.stop[0] = True
        self.message = "Stopping..."
        if not self.busy() and self.k40 is not None:
            with self.lock:
                self.k40.e_stop()
            self.pos = None
            self.message = "Stopped: Home before continuing"

    # --- jobs -----------------------------------------------------------------
    def _start(self, target, name):
        self._need_idle()
        if self.pos is None:
            raise RuntimeError("Head position unknown: Home first")
        self.stop = [False]
        self.error = None
        self.job = threading.Thread(target=target, name=name, daemon=True)
        self.job.start()

    def run_job(self, spec, dry_run_file=None):
        """Validate now (raise on bad input); run in background. dry_run_file: write EGV instead."""
        x, y = float(spec["x"]), float(spec["y"])
        w, h = float(spec["width"]), float(spec["height"])
        self._check_in_bed(x, y, w, h)
        if dry_run_file:
            head = (0.0, 0.0)
        elif self.pos is None:
            raise RuntimeError("Head position unknown: Home first")
        else:
            head = (self.pos[0] - x, self.pos[1] - y)
        errors = _capture_errors()
        eng, ops = build_job((self.k40, self.stop, self._set_status), spec, head)
        if errors:
            raise RuntimeError(errors[0])
        if dry_run_file:
            eng.send_data(ops, output_filename=dry_run_file)
            if errors:
                raise RuntimeError(errors[0])
            return ops

        def work():
            try:
                with self.lock:
                    self.message = "Sending job: " + ops.replace("_", " ")
                    eng.send_data(ops)  # starts and ends at the parked head
                    if errors:
                        raise RuntimeError(errors[0])
                self.message = "Job complete"
            except Exception as e:
                self.error = str(e)
                self.message = "Job stopped" if self.stop[0] else "Job failed"
                self.pos = None  # head may be anywhere
        self._start(work, "laser-job")
        return ops

    def trace(self, x, y, w, h, speed=50.0):
        """Run the head around the design box with the laser off."""
        x, y, w, h = float(x), float(y), float(w), float(h)
        self._check_in_bed(x, y, w, h)
        errors = _capture_errors()
        eng = Engine(self.k40, self.stop, self._set_status, w, h,
                     {"trace_speed": str(min(float(speed), 100.0)), "trace_w_laser": 0})
        hi, wi = h / MM_PER_IN, w / MM_PER_IN
        eng.trace_coords = [[0, hi, 1], [wi, hi, 1], [wi, 0, 1], [0, 0, 1], [0, hi, 1]]
        if self.pos is None:
            raise RuntimeError("Head position unknown: Home first")
        _start_at_head([eng.trace_coords], (self.pos[0] - x, self.pos[1] - y))

        def work():
            try:
                with self.lock:
                    eng.send_data("Trace_Eng")  # starts and ends at the parked head
                    if errors:
                        raise RuntimeError(errors[0])
                self.message = "Trace complete"
            except Exception as e:
                self.error = str(e)
                self.message = "Trace stopped" if self.stop[0] else "Trace failed"
                self.pos = None
        self._start(work, "laser-trace")
