"""Camera loop: capture → hand landmarks → gesture → actions, plus the preview frame."""
import math
import os
import random
import threading
import time
from collections import deque

import cv2
import mediapipe as mp
from mediapipe.tasks.python.core.base_options import BaseOptions
from mediapipe.tasks.python import vision

from . import actions, boost
from .config import APP_DIR, MODEL_PATH, MODEL_URL
from .gestures import (BuiltinClassifier, CustomClassifier, IntentGate, OneEuro, Stabilizer,
                       SwipeDetector, Trackpad, features, finger_weight, knuckle_anchor,
                       palm_anchor)

POINTER_LIKE = ("point", "L", "pinch", "pinch_middle")
STEADY_SPEED = 0.9   # palm speed (frame widths/s) above which no new gesture may start


class _Hands:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _subset(res, keep):
    """The detection result with only the hands in `keep`."""
    pick = lambda lst: [lst[k] for k in keep if k < len(lst)]
    return _Hands(hand_landmarks=pick(res.hand_landmarks), handedness=pick(res.handedness or []),
                  hand_world_landmarks=pick(getattr(res, "hand_world_landmarks", None) or []))


def hand_cut_off(lm, margin=0.0):
    """True when part of the hand is outside the picture: its finger readings are guesses."""
    return any(x < -margin or x > 1 + margin or y < -margin or y > 1 + margin for x, y, _ in lm)

# Small 640x480 frames gain nothing from OpenCV's thread pool, and its idle workers cost CPU.
cv2.setNumThreads(1)

CONNECTIONS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
               (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16),
               (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]
ACCENT = (80, 200, 255)  # BGR amber
GREEN = (120, 220, 120)
RED = (90, 90, 240)


class FrameGrabber:
    """Reads the camera on its own thread and keeps only the newest frame.

    Reading in the main loop lets frames queue up in the driver whenever processing
    takes a moment, so the cursor responds to where the hand *was*. Here the loop
    always gets the latest picture."""

    def __init__(self, cap):
        self.cap = cap
        self.cond = threading.Condition()
        self.frame, self.seq, self.t = None, 0, 0.0
        self.alive = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        boost.boost_thread()
        while self.alive:
            ok, f = self.cap.read()
            if not ok:
                time.sleep(0.02)
                continue
            with self.cond:
                self.frame, self.seq, self.t = f, self.seq + 1, time.perf_counter()
                self.cond.notify_all()

    def get(self, last_seq, timeout=1.0):
        with self.cond:
            self.cond.wait_for(lambda: self.seq != last_seq or not self.alive, timeout)
            return self.frame, self.seq, self.t

    def stop(self):
        self.alive = False
        self.thread.join(timeout=2)


def open_camera(index):
    """Open the webcam, returning (capture, route name).

    Windows Media Foundation (MSMF) first: measured on this laptop it is ready in 0.9 s
    and gives 30 fps, where DirectShow took 2-2.7 s (setting each property renegotiates
    with the camera) and, ignoring the MJPG request, delivered 20 fps. DirectShow stays
    as the fallback for cameras MSMF can't open."""
    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        if cap.read()[0]:
            return cap, "Media Foundation"
    cap.release()
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    # Ask for compressed 30 fps; many webcams only reach 30 fps at 640x480 in MJPG.
    # Cameras that can't simply ignore the request.
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap, "DirectShow"


def ensure_model(log):
    """The hand model ships with the app. Nothing is downloaded at run time: the app
    makes no internet connections at all, and camera data never leaves this PC."""
    if os.path.exists(MODEL_PATH):
        return
    log(f"Hand model missing: {MODEL_PATH}. Reinstall DotGesture, or put hand_landmarker.task "
        f"there yourself (from {MODEL_URL}).")
    raise FileNotFoundError(MODEL_PATH)


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.thread = None
        self.running = False
        self.paused = False
        self.frame = None            # latest annotated BGR frame for the GUI
        self.frame_lock = threading.Lock()
        self.status = {"gesture": "-", "app": "-", "fps": 0.0, "hand": False, "custom_dist": None}
        self.logs = deque(maxlen=200)
        self.trace = deque(maxlen=1200)  # last ~60 s of per-frame readings, for diagnostics
        self.log_count = 0
        self.want_preview = True     # GUI turns this off while its window is hidden
        self.recording = None        # dict while teaching a gesture
        self.record_result = None    # outcome of the last teaching, for the GUI
        self.error = None
        from .facelock import FaceGuard
        self.face = FaceGuard(self.log)  # face lock (gestures only for the owner)

    # ---- public API ----------------------------------------------------------------
    def log(self, msg):
        self.logs.append(time.strftime("%H:%M:%S ") + msg)
        self.log_count += 1

    def start(self):
        if self.running:
            return
        self.running, self.error = True, None
        self.start_t = time.perf_counter()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        self.thread = None

    def dump_trace(self):
        """Write the recent per-frame readings to run/trace.json (asked for by 'dump')."""
        import json
        path = os.path.join(APP_DIR, "run", "trace.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(self.trace), f)
        self.log("Saved what the camera saw (diagnostics)")

    def toggle_pause(self):
        self.paused = not self.paused
        self.log("Paused (hold the pause gesture again to resume)" if self.paused else "Resumed")

    def record(self, name, seconds=3.0, countdown=2.0):
        t = time.perf_counter()
        self.recording = {"name": name, "start": t + countdown, "end": t + countdown + seconds, "samples": []}

    def get_frame(self):
        with self.frame_lock:
            return self.frame

    # ---- loop ----------------------------------------------------------------------
    def _run(self):
        try:
            # Stay fast while another app is in front (see boost.py).
            self.log("Speed: " + boost.full_speed(True))
            boost.boost_thread(boost.THREAD_PRIORITY_HIGHEST)
            ensure_model(self.log)
            self._loop()
        except Exception as e:  # surface it in the GUI instead of dying silently
            self.error = str(e)
            self.log(f"Engine stopped: {e}")
        finally:
            boost.full_speed(False)
            self.running = False

    def _loop(self):
        s = self.cfg.settings
        t_open = time.perf_counter()
        cap, route = open_camera(int(s["camera_index"]))
        t_cam = time.perf_counter() - t_open
        if not cap.isOpened():
            raise RuntimeError("Could not open the camera (is another app using it?)")
        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=MODEL_PATH),
            running_mode=vision.RunningMode.VIDEO, num_hands=1,
            min_hand_detection_confidence=0.6, min_hand_presence_confidence=0.6,
            min_tracking_confidence=0.6)
        landmarker = vision.HandLandmarker.create_from_options(opts)
        # A second tracker that follows two hands. Looking for a second hand is costly (the
        # hand finder runs on every frame while fewer hands than wanted are tracked), so the
        # one-hand tracker does the everyday work; this one only checks for a second hand a
        # couple of times a second, and takes over while both hands are in view.
        # It's loaded only while a hand is around (17 ms to load) and unloaded after 30 s
        # without one: idle, that's ~40 fewer threads and ~20 MB less memory.
        opts2 = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=MODEL_PATH),
            running_mode=vision.RunningMode.VIDEO, num_hands=2,
            min_hand_detection_confidence=0.6, min_hand_presence_confidence=0.6,
            min_tracking_confidence=0.6)
        landmarker2 = None
        two_mode, two_seen, two_check = False, 0.0, 0.0
        prev_wrist = None
        builtin2 = BuiltinClassifier()
        two = actions.TwoHands(self.log)
        builtin, custom = BuiltinClassifier(), CustomClassifier()
        stab, swipe = Stabilizer(), SwipeDetector()
        fx, fy = OneEuro(), OneEuro()
        pad = Trackpad()
        vanchor = None          # fingertip/knuckle blend that steers the cursor
        prev_tip = prev_knuckle = None
        active_custom, active_ver = set(), -1
        prev_palm = None
        want_frames, pointer_block_until = 0, 0.0
        prev_p, closing_until = None, 0.0
        prev_p_frame = None
        scroll_break = 0   # frames in a row the scroll pose has been lost
        scroll_pinch = 0.0  # when a run of pinch-looking frames began while scrolling
        cursor_t = -1.0     # last time the cursor was following the hand
        dispatcher = actions.Dispatcher(self.cfg, self.log, self.toggle_pause)
        switcher = actions.AppSwitcher(self.log)
        desk = actions.DesktopSlide(self.log)
        intent = IntentGate()      # a gesture you made, or just a hand passing by?
        face = self.face           # face lock, and hands resting on your face are not gestures
        face_note = -100.0
        locked = False
        swipe2 = SwipeDetector()   # two fingers (peace) sideways: Back / Forward
        grab = actions.WindowGrab(self.log)
        sw, sh = actions.screen_size()
        glide = actions.get_glide()
        fw = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640
        fh = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480
        aspect = fh / fw  # makes up/down and left/right hand movement equally fast
        self.log(f"Camera started ({int(fw)}x{int(fh)} via {route}; camera {t_cam:.1f} s, "
                 f"ready {time.perf_counter() - self.start_t:.1f} s after start)")

        t0 = time.perf_counter()
        last_ts = -1
        app, app_check = None, 0.0
        own_pid = os.getpid()
        fast = actions.FastMouse(self.log)
        grabber = FrameGrabber(cap)
        seq = 0
        pointer_seen = 0.0
        errors = 0
        last_seen = time.perf_counter()
        fps_t, fps_n = time.perf_counter(), 0
        last_cursor = None
        prev_small, last_detect, last_motion = None, 0.0, 0.0
        try:
            while self.running:
                s = self.cfg.settings
                frame, new_seq, cap_t = grabber.get(seq)
                if frame is None or new_seq == seq:
                    continue
                seq = new_seq
                now = cap_t  # time the picture was taken, not when we got round to it
                frame = cv2.flip(frame, 1)  # mirror: moving right moves the cursor right
                ts = int((now - t0) * 1000)
                if ts <= last_ts:
                    ts = last_ts + 1
                last_ts = ts
                try:
                    # With no hand in view MediaPipe runs its costly palm detector on every frame.
                    # While idle, only run it when the picture changes (or every 2 s as a safety net).
                    run_detect = True
                    if now - last_seen > 3 and not self.recording:
                        small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (80, 60))
                        moved = prev_small is None or cv2.absdiff(small, prev_small).mean() > 2.5
                        prev_small = small
                        if moved:
                            last_motion = now
                        run_detect = moved or now - last_detect > 2.0
                    else:
                        prev_small = None
                    found = None
                    if run_detect:
                        last_detect = now
                        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                        if two_mode:
                            res = landmarker2.detect_for_video(img, ts)
                            if len(res.hand_landmarks) >= 2:
                                two_seen = now
                            elif now - two_seen > 1.0:      # second hand gone: back to one
                                two_mode = False
                        else:
                            res = landmarker.detect_for_video(img, ts)
                            if res.hand_landmarks and now - two_check > 0.3:
                                two_check = now
                                if landmarker2 is None:
                                    landmarker2 = vision.HandLandmarker.create_from_options(opts2)
                                res2 = landmarker2.detect_for_video(img, ts)
                                if len(res2.hand_landmarks) >= 2:
                                    two_mode, two_seen, res = True, now, res2
                        if res.hand_landmarks:
                            found = res
                    lock_on = bool(s.get("face_lock")) and face.enrolled
                    # Nobody there: look for faces every 2 s. With face lock on, look again
                    # as soon as the picture changes, so someone sitting down unlocks at once.
                    face.update(frame, now, idle=now - last_seen > 3 and (not lock_on or now - last_motion > 1.0),
                                check_owner=lock_on)
                    self.status["face"] = now - face.faces_t < face.KEEP_S
                    if lock_on and not face.owner_present(now):
                        # Face lock: nobody's hands count until the owner is in view.
                        if found and not locked:
                            self.log("Face lock: no added person in view - ignoring hands")
                        locked = True
                        found = None
                        if fast.g is not None:
                            fast.release(glide)
                    elif locked:
                        locked = False
                        self.log(f"Face lock: {', '.join(face.present_names(now))} - gestures on")
                    self.status["locked"] = locked
                    if found and lock_on and fast.g is None:
                        mine = [k for k, h in enumerate(found.hand_landmarks)
                                if face.hand_is_owners([(p.x, p.y) for p in h], now)]
                        if len(mine) < len(found.hand_landmarks):
                            found = _subset(found, mine) if mine else None
                    if found and fast.g is None and not grab.active:
                        # A hand on your face or head (resting your chin, scratching, fixing
                        # your hair) is not a gesture: treat it as no hand at all.
                        keep = [k for k, h in enumerate(found.hand_landmarks)
                                if not face.hand_at_face([(p.x, p.y) for p in h], now)]
                        if len(keep) < len(found.hand_landmarks):
                            if now - face_note > 10:
                                face_note = now
                                self.log(f"Hand at your face: ignored (hand {face.last_ratio:.2f} of the face's size)")
                            found = _subset(found, keep) if keep else None

                    if custom.version != self.cfg.version:
                        custom.rebuild(self.cfg.custom, self.cfg.version)
                    if active_ver != self.cfg.version:  # taught gestures that do something
                        active_ver = self.cfg.version
                        with self.cfg.lock:
                            active_custom = {m["gesture"] for p in self.cfg.data["profiles"].values()
                                             for m in p if m.get("action") != "none"} & set(self.cfg.custom)

                    if now - app_check > 0.5:
                        app_check = now
                        pid, name = actions.foreground_app()
                        if pid != own_pid and name:
                            app = name
                    mappings = self.cfg.mappings_for(app)
                    self.status["app"] = app if app in self.cfg.data["profiles"] else f"{app or '-'} (default)"

                    lm = anchor = None
                    raw = raw2 = None
                    pinch_pt = pinch_pt2 = None
                    second_hand = False
                    steady = True
                    if found:
                        last_seen = now
                        hands = [[(p.x, p.y, p.z) for p in h] for h in found.hand_landmarks]
                        # The main hand is the one that was being followed: nearest to where
                        # its wrist was. A second hand only adds the two-hand gestures.
                        pi = 0
                        if len(hands) > 1 and prev_wrist is not None:
                            pi = min(range(len(hands)), key=lambda k: (hands[k][0][0] - prev_wrist[0]) ** 2
                                     + (hands[k][0][1] - prev_wrist[1]) ** 2)
                        lm = hands[pi]
                        prev_wrist = lm[0]
                        hand = found.handedness[pi][0].category_name if found.handedness else "Right"
                        anchor = palm_anchor(lm)
                        builtin.up = builtin2.up = face.head_up(now)   # thumbs up = toward your head
                        feat = features(lm, hand)
                        wlist = getattr(found, "hand_world_landmarks", None) or []
                        wl = [(p.x, p.y, p.z) for p in wlist[pi]] if len(wlist) > pi else None
                        pinch_pt = ((lm[4][0] + lm[8][0]) / 2, (lm[4][1] + lm[8][1]) / 2)
                        if len(hands) > 1:
                            second_hand = True
                            o = 1 - pi
                            lm2 = hands[o]
                            wl2 = [(p.x, p.y, p.z) for p in wlist[o]] if len(wlist) > o else None
                            raw2 = builtin2.classify(lm2, s["pinch_on"], s["pinch_off"], wl2)
                            if hand_cut_off(lm2) and raw2 not in POINTER_LIKE:
                                raw2 = None
                            pinch_pt2 = ((lm2[4][0] + lm2[8][0]) / 2, (lm2[4][1] + lm2[8][1]) / 2)
                        braw = builtin.classify(lm, s["pinch_on"], s["pinch_off"], wl)
                        name, dist = (custom.classify(feat, s["custom_threshold"], active_custom)
                                      if active_custom else (None, None))
                        self.status["custom_dist"] = dist
                        # Your own gesture beats a built-in one, but a pointing or clicking
                        # pose (used all the time) is only overridden by a very close match.
                        if name and braw in POINTER_LIKE and dist > s["custom_threshold"] * 0.6:
                            name = None
                        raw = name or braw
                        # The peace (scroll) sign is trusted too: scrolling down takes the
                        # wrist below the picture's edge while both fingers stay clearly in view.
                        if hand_cut_off(lm) and raw not in POINTER_LIKE and raw != "peace":
                            raw = None  # part of the hand is outside the picture: don't guess
                        if prev_palm is not None:
                            v = ((anchor[0] - prev_palm[0]) ** 2 + (anchor[1] - prev_palm[1]) ** 2) ** 0.5
                            steady = v / max(now - prev_palm[2], 1e-3) < STEADY_SPEED
                        prev_palm = (anchor[0], anchor[1], now)
                    else:
                        feat = None
                        prev_palm = None
                        prev_wrist = None
                    self._record_sample(feat, now, raw)
                    if found and prev_p_frame is not None:
                        prev_p = prev_p_frame
                    prev_p_frame = (builtin.p_idx, now) if found and builtin.p_idx is not None else None
                    self.status["hand"] = lm is not None
                    intent.update(now, raw, lm is not None)

                    # gesture lifecycle ------------------------------------------------
                    act = dispatcher.active
                    if (act and act["m"].get("action") == "scroll" and raw
                            and raw.startswith("pinch")):
                        # Two fingers up, moving: the thumb drifts near a fingertip and the
                        # frame reads as a pinch. While scrolling a short run of those is a
                        # misread, not a new gesture: it must neither click nor end the
                        # scroll. A pinch held on (0.3 s) is real and ends scrolling.
                        scroll_pinch = scroll_pinch or now
                        if now - scroll_pinch < 0.3:
                            raw = act["m"]["gesture"]
                    else:
                        scroll_pinch = 0.0
                    if (act and act["m"].get("action") == "scroll" and act["m"]["gesture"] == "peace"
                            and raw != "peace" and lm is not None
                            and builtin.bends[0] > 0.3 and builtin.bends[1] > 0.0):
                        # Scrolling and the index and middle fingers are still up: the frame
                        # was misread (moving fingers blur into "point" or "L") or the hand
                        # touched the picture's edge. It's still the scroll pose.
                        raw = "peace"
                    for kind, g in stab.update(raw, s["stable_frames"], s["release_frames"], now, steady):
                        if kind == "end":
                            dispatcher.end(now)
                        else:
                            m = mappings.get(g)
                            if g in ("thumbs_up", "thumbs_down", "fist") and now - cursor_t < 0.6:
                                # Pointing with the finger toward the camera can read as a
                                # thumb up, and a pinch held closed turns into a fist. While
                                # you are moving the cursor or clicking, or just were, those
                                # aren't volume or play/pause requests.
                                m = None
                            if (m and m.get("action") not in ("none", "mouse", "scroll", "app_switch")
                                    and not intent.formed_into(g)):
                                # The hand came into view already in this shape (a resting
                                # fist, a raised open hand): not a request. Make some other
                                # shape first, then this one.
                                self.log(f"{g} ignored: hand arrived like that")
                                m = None
                            if (m and m.get("action") == "app_switch") or switcher.open                                     or g == switcher.suppress or grab.active or g == grab.suppress:
                                m = None   # the app switcher / window grab (below) handle these
                            if (m and m.get("action") not in ("none", "mouse")  # mouse: fast path below
                                    and (not self.paused or m.get("action") == "pause")):
                                dispatcher.start(m, now, anchor)
                    act = dispatcher.active
                    if act and act["m"].get("action") == "scroll" and raw != act["m"]["gesture"]:
                        # A misread frame or two just skips those frames; the pose lost for three frames
                        # in a row means the hand is leaving (going to rest), so the movement
                        # not yet sent is dropped instead of scrolling the page.
                        scroll_break += 1
                        if scroll_break >= 3 or lm is None:   # hand gone: drop what's unsent
                            dispatcher.hold_scroll()
                        dispatcher.update(now, None)
                    else:
                        scroll_break = 0
                        dispatcher.update(now, anchor)
                    # No clicks while scrolling or just after: fingers going into or out of the
                    # two-finger pose pass close to the thumb and read as a pinch.
                    in_scroll = bool(dispatcher.active) and dispatcher.active["m"].get("action") == "scroll"
                    # two hands: pinch both to zoom, L with both for a screenshot
                    two.update(now, raw, raw2, pinch_pt, pinch_pt2, not self.paused,
                               builtin.p_idx if lm is not None else None,
                               builtin2.p_idx if second_hand else None, s["pinch_off"])
                    click_ok = (not self.paused and not in_scroll and not two.busy
                                and now >= pointer_block_until - 0.1
                                and (fast.g is not None or intent.settled(now)))  # not as the hand arrives
                    # Second hand in view: a pinch waits a little longer before clicking, so
                    # pinching both hands to zoom (one a moment after the other) isn't a click.
                    # Not while snipping after a two-hand L: then the drag must start at once.
                    fs = (dict(s, click_frames=s.get("click_frames", 2) + 3)
                          if second_hand and not two.recent_shot(now) else s)
                    fast.update(raw, mappings, anchor, now, fs, glide, click_ok,
                                builtin.p_idx if lm is not None else None)
                    self.status["gesture"] = fast.g or stab.current or "-"

                    # four fingers sliding sideways: next / previous virtual desktop --------
                    desk.update(now, raw, stab.current, anchor,
                                s.get("desktop_slide", True) and not self.paused and fast.g is None
                                and not grab.active and not switcher.open and not second_hand
                                and intent.settled(now))   # a slide proves itself: still start, then travel
                    if desk.busy:
                        swipe._reset()

                    # app switcher: hold the open hand, slide, fist picks ---------------
                    # every gesture set to "Switch apps" opens it (the steady pose picks which)
                    sw_gs = [g for g, m in mappings.items() if m.get("action") == "app_switch"]
                    sw_g = stab.current if stab.current in sw_gs else (
                        "open_palm" if "open_palm" in sw_gs and stab.current == "four" else
                        (switcher.gesture if switcher.open else (sw_gs[0] if sw_gs else None)))
                    self.status["switch_gesture"] = ",".join(sw_gs) or None
                    switcher.update(now, sw_g, stab.current, stab.since, raw, anchor,
                                    not self.paused and fast.g is None and not grab.active
                                    and not second_hand and not two.busy   # two-hand gestures
                                    and now - grab.ended > 1.0 and not desk.busy
                                    and (switcher.open or now - cursor_t >= 0.6)
                                    and (switcher.open or intent.formed_into(*sw_gs, "four")))
                    if switcher.open:
                        swipe._reset()   # sliding to choose an app isn't a swipe

                    self.trace.append({
                        "t": round(now, 3), "raw": raw, "cur": stab.current,
                        "a": [round(anchor[0], 3), round(anchor[1], 3)] if anchor else None,
                        "steady": steady, "f": list(builtin.fingers) if lm is not None else None,
                        "b": [round(b, 2) for b in builtin.bends] if lm is not None else None,
                        "cur_t": round(now - cursor_t, 2), "sw": switcher.open,
                        "hold": round(now - switcher.hold[0], 2) if switcher.hold else None,
                        "fast": fast.g, "act": (dispatcher.active or {}).get("m", {}).get("gesture"), "swg": sw_g,
                        "raw2": raw2, "zoom": two.zooming,
                        "p": round(builtin.p_idx, 3) if lm is not None and builtin.p_idx is not None else None,
                        "th": round(builtin.thumb_across, 2) if lm is not None and builtin.thumb_across is not None else None,
                        "flat": builtin.flat if lm is not None else None,
                        "face": now - face.faces_t < face.KEEP_S, "locked": locked})

                    # window grab: point at a title bar, fist grabs, open hand drops ----
                    grab.update(now, raw, lm is not None, cursor_t,
                                not self.paused and fast.g is None and not switcher.open
                                and s["pointer_enabled"],
                                lambda: actions.title_bar_at(*actions.cursor_pos()))
                    if grab.active or now - grab.ended < 0.6:
                        swipe._reset()   # opening the hand to drop isn't a swipe

                    if not self.paused and not switcher.open and not grab.active                             and now - grab.ended >= 0.6:
                        sname = swipe.update(anchor, raw, s, now)
                        # Two-finger sideways swipe. The peace sign is also the scroll pose,
                        # but scrolling follows up/down movement only: a fast, straight
                        # sideways move is a swipe, and what it scrolled on the way is dropped.
                        s2 = swipe2.update(anchor, raw, dict(s, swipe_gestures=["peace"],
                                                             swipe_distance=s.get("swipe2_distance", 0.15)), now)
                        if s2 in ("swipe_left", "swipe_right") and not sname:
                            sname = s2.replace("swipe_", "swipe2_")
                            dispatcher.hold_scroll()
                        if sname:
                            self.log(f"Detected {sname}")
                            m = mappings.get(sname)
                            if m and m.get("action") not in (None, "none"):
                                dispatcher.run_once(m)

                    # pointer ------------------------------------------------------------
                    # Move the cursor for the pointer gestures, for any unrecognised pose with the
                    # index finger up, and while a mouse button is held. A pose that drops out
                    # for a frame or two keeps the cursor tracking (grace period) instead of
                    # stopping and restarting it.
                    index_up = bool(lm) and builtin.fingers[1]
                    want = lm is not None and (raw in s["pointer_gestures"] or fast.g is not None or grab.active
                                               or (raw is None and index_up))
                    if want:
                        pointer_seen = now
                    want_frames = want_frames + 1 if want else 0
                    in_grace = lm is not None and now - pointer_seen < s.get("pointer_grace_ms", 250) / 1000
                    # (the app switcher also holds the cursor still: the hand is choosing an app)
                    blocking = switcher.open or two.zooming or (bool(dispatcher.active)
                                                  and dispatcher.active["m"].get("action") == "scroll")
                    scrolling = blocking or two.busy
                    if blocking:    # (a two-hand L hold leaves no after-block: the snip needs the cursor)
                        pointer_block_until = now + 0.5   # hand going to rest after scrolling
                    engaged = vanchor is not None
                    # The cursor only *starts* following on a deliberate point: two frames in a
                    # row, hand not swinging, not right after scrolling. A pinch always may.
                    can_engage = fast.g is not None or grab.active or (want_frames >= 2 and steady
                                                         and now >= pointer_block_until)
                    cursor_on = (s["pointer_enabled"] and not self.paused and not scrolling
                                 and ((engaged and (want or in_grace)) or (want and can_engage)))
                    if cursor_on:
                        cursor_t = now
                        glide.begin()
                        # Steer with a blend of the knuckles and the index fingertip, mixed
                        # as movement (not position), so the blend can change without jumps.
                        knuckle, tip = knuckle_anchor(lm), (lm[8][0], lm[8][1])
                        w = finger_weight(builtin, s) if fast.g is None and not grab.active else 0.0
                        if vanchor is None:
                            vanchor = list(knuckle)
                        else:
                            for i in (0, 1):
                                vanchor[i] += ((1 - w) * (knuckle[i] - prev_knuckle[i])
                                               + w * (tip[i] - prev_tip[i]))
                        prev_knuckle, prev_tip = knuckle, tip
                        fx.min_cutoff = fy.min_cutoff = s["smoothing"]
                        fx.beta = fy.beta = s["responsiveness"]
                        x, y = fx(vanchor[0], now), fy(vanchor[1], now)
                        if s.get("pointer_mode", "trackpad") == "absolute":
                            bx0, bx1, by0, by1 = s["box_left"], s["box_right"], s["box_top"], s["box_bottom"]
                            nx = min(max((x - bx0) / max(bx1 - bx0, 0.05), 0), 1)
                            ny = min(max((y - by0) / max(by1 - by0, 0.05), 0), 1)
                            glide.set_target(nx * (sw - 1), ny * (sh - 1))
                        else:
                            dx, dy = pad.update(x, y, now, s, sw, aspect)
                            # Fingers closing fast toward a pinch: hold the cursor where it is,
                            # so the tap lands on what you were pointing at.
                            p = builtin.p_idx
                            if p is not None and prev_p is not None and fast.g is None:
                                if p < s["pinch_off"] + 0.45 and (prev_p[0] - p) / max(now - prev_p[1], 1e-3) > 0.9:
                                    closing_until = now + 0.15
                            if (dx or dy) and now >= closing_until:
                                glide.nudge(dx, dy)
                            last_cursor = (x, y, now)
                    elif lm is None and now - pointer_seen < s.get("pointer_grace_ms", 250) / 1000:
                        pass  # hand missed for a frame: keep the tracking state, carry on next frame
                    else:
                        if last_cursor is not None or fx.x is not None:
                            glide.end()
                        fx.reset(); fy.reset(); pad.reset()
                        vanchor = prev_tip = prev_knuckle = None
                        last_cursor = None

                    # preview + fps ------------------------------------------------------
                    fps_n += 1
                    if lm is not None:  # how long from camera picture to cursor/action, in ms
                        lat = (time.perf_counter() - now) * 1000
                        self.status["latency_ms"] = 0.9 * self.status.get("latency_ms", lat) + 0.1 * lat
                    if now - fps_t >= 1:
                        self.status["fps"] = fps_n / (now - fps_t)
                        fps_t, fps_n = now, 0
                    if (s["show_preview"] and self.want_preview) or self.recording:
                        self._draw(frame, lm, s, cursor_on)
                        with self.frame_lock:
                            self.frame = frame
                    if landmarker2 is not None and not two_mode and now - last_seen > 30:
                        landmarker2.close()
                        landmarker2 = None
                    if now - last_seen > 3 and not self.recording:
                        if boost.full_speed(False) != "unchanged":
                            self.log("Nobody in view: power saving on")
                        time.sleep(1 / max(s["idle_fps"], 1))  # nobody there: save battery
                    elif boost.full_speed(True) != "unchanged":
                        self.log("Hand in view: full speed")
                except Exception as e:  # one bad frame must never stop gesture control
                    fast.release(glide)
                    errors += 1
                    if errors <= 3 or errors % 100 == 0:
                        self.log(f"Skipped a frame after an error ({errors}): {e!r}")

        finally:
            steps, t_stop = [], time.perf_counter()

            def step(name, fn, *a):
                t = time.perf_counter()
                fn(*a)
                steps.append((time.perf_counter() - t, name))
            step("camera thread", grabber.stop)
            step("mouse", fast.release, glide)
            glide.end()
            step("keys", dispatcher.end)
            step("app switcher", switcher.close)
            grab.drop()
            two.stop()
            step("hand tracker", landmarker.close)
            if landmarker2 is not None:
                step("two-hand tracker", landmarker2.close)
            step("camera release", cap.release)
            with self.frame_lock:
                self.frame = None
            took = time.perf_counter() - t_stop
            slow = max(steps)
            self.log(f"Camera stopped ({took:.1f} s" + (f"; slowest: {slow[1]} {slow[0]:.1f} s)" if took > 0.5 else ")"))

    def _record_sample(self, feat, now, seen=None):
        r = self.recording
        if not r:
            return
        if r["start"] <= now <= r["end"]:
            if feat is not None:
                r["samples"].append(feat)
                r.setdefault("seen", []).append(seen)
        elif now > r["end"]:
            samples = r["samples"]
            self.recording = None
            name = r["name"]
            if len(samples) < 8:
                msg = "I couldn't see your hand clearly. Keep it inside the picture and try again."
                self.record_result = {"name": name, "ok": False, "msg": msg}
                self.log(f"Teaching '{name}' failed: hand not visible")
                return
            if len(samples) > 40:
                samples = random.sample(samples, 40)
            with self.cfg.lock:
                self.cfg.custom[name] = samples
            self.cfg.save()
            # Does it look like a built-in gesture? Then that one will stop working.
            seen_list = [x for x in r.get("seen", []) if x and x != name]
            clash = max(set(seen_list), key=seen_list.count) if seen_list else None
            if clash and seen_list.count(clash) < len(r.get("seen", [])) * 0.5:
                clash = None
            self.record_result = {"name": name, "ok": True, "count": len(samples), "clash": clash}
            self.log(f"Learned gesture '{name}' from {len(samples)} frames")

    def _draw(self, frame, lm, s, cursor_on):
        h, w = frame.shape[:2]
        if s.get("pointer_mode", "trackpad") == "absolute":
            box = (int(s["box_left"] * w), int(s["box_top"] * h), int(s["box_right"] * w), int(s["box_bottom"] * h))
            cv2.rectangle(frame, box[:2], box[2:], GREEN if cursor_on else (110, 110, 110), 1)
        if lm:
            pts = [(int(x * w), int(y * h)) for x, y, _ in lm]
            for a, b in CONNECTIONS:
                cv2.line(frame, pts[a], pts[b], ACCENT, 2)
            for p in pts:
                cv2.circle(frame, p, 3, (255, 255, 255), -1)
            ax, ay = knuckle_anchor(lm)  # the point that drives the cursor
            cv2.circle(frame, (int(ax * w), int(ay * h)), 7, GREEN if cursor_on else (110, 110, 110), 2)
        # Gesture name, pause and countdown are shown by the window itself; while recording,
        # a red frame round the picture makes it obvious the camera is taking samples.
        r = self.recording
        if r and time.perf_counter() >= r["start"]:
            cv2.rectangle(frame, (2, 2), (w - 3, h - 3), RED, 4)
