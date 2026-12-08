"""Hand pose recognition: built-in poses, taught (custom) poses, swipes, smoothing."""
import math
import time
from collections import deque

import numpy as np

WRIST = 0
TIPS = [4, 8, 12, 16, 20]
PIPS = [3, 6, 10, 14, 18]


def _d(a, b):
    return math.dist(a[:2], b[:2])


def hand_size(lm):
    return max(_d(lm[0], lm[9]), 1e-6)


def palm_anchor(lm):
    """A point that barely moves when fingers pinch: mean of wrist and knuckles."""
    pts = [lm[i] for i in (0, 5, 9, 13, 17)]
    return (sum(p[0] for p in pts) / 5, sum(p[1] for p in pts) / 5)


def knuckle_anchor(lm):
    """Cursor anchor: the four knuckles. They hardly move when the fingertips pinch,
    but follow wrist movements more than the palm centre does."""
    pts = [lm[i] for i in (5, 9, 13, 17)]
    return (sum(p[0] for p in pts) / 4, sum(p[1] for p in pts) / 4)


class Trackpad:
    """Hand position (smoothed, frame units) -> cursor movement in pixels, like a touchpad.

    Shake is filtered by *distance*, not speed: while the hand rests, the cursor stays put
    until the hand leaves a small circle around where it rested. Once moving, every bit of
    movement counts, however slow, so careful millimetre moves reach the cursor. Faster
    moves get extra gain (acceleration), as on a laptop touchpad."""

    REST_S = 0.3  # still this long (within the circle) = resting again

    def __init__(self):
        self.reset()

    def reset(self):
        self.last = self.rest = self.hold = None
        self.moving = False
        self.hold_t = 0.0
        self.vs = 0.0                     # hand speed, averaged over ~0.15 s

    def update(self, x, y, t, s, screen_w, aspect):
        y = y * aspect                    # frame height is shorter than its width
        r = s.get("pointer_jitter", 0.018) / 4
        if self.last is None:
            self.last, self.rest, self.hold, self.hold_t = (x, y, t), (x, y), (x, y), t
            return 0.0, 0.0
        lx, ly, lt = self.last
        self.last = (x, y, t)
        dt = max(t - lt, 1e-3)
        dx, dy = x - lx, y - ly
        if not self.moving:
            ox, oy = x - self.rest[0], y - self.rest[1]
            d = math.hypot(ox, oy)
            if d < r:
                return 0.0, 0.0
            self.moving = True
            self.hold, self.hold_t = (x, y), t
            k = (d - r) / d               # only the part beyond the circle: no jump
            dx, dy = ox * k, oy * k
        elif math.hypot(x - self.hold[0], y - self.hold[1]) > r:
            self.hold, self.hold_t = (x, y), t
        elif t - self.hold_t > self.REST_S:
            self.moving = False
            self.rest = self.hold
        v = math.hypot(dx, dy) / dt       # frame widths per second
        accel = 1 + s.get("acceleration", 2.0) * min(v / 0.5, 2.5)
        gain = s.get("sensitivity", 2.0) * screen_w * accel * self.precision(v, dt, s)
        return dx * gain, dy * gain

    def precision(self, v, dt, s):
        """Precision zone: slow, careful movement (homing in on a small button) moves the
        cursor less per centimetre, like a mouse's 'enhance pointer precision'; normal and
        fast moves are untouched. Judged on the speed averaged over a few frames, so one
        quick frame of camera noise doesn't count as a fast move."""
        self.vs += (v - self.vs) * min(dt / 0.15, 1.0)
        lo = 1.0 - s.get("precision", 0.6)          # gain left at the slowest speeds
        k = min(max((self.vs - 0.03) / (0.25 - 0.03), 0.0), 1.0)
        k = k * k * (3 - 2 * k)                     # smooth step: no sudden change in feel
        return lo + (1 - lo) * k


def finger_weight(clf, s):
    """How much the index fingertip (vs. the knuckles) steers the cursor right now.

    Pointing, the fingertip counts, so small finger moves are enough. As the thumb comes
    in for a pinch it fades out, so closing the pinch doesn't drag the cursor."""
    if not clf.fingers[1] or clf.p_idx is None:
        return 0.0
    full, none = s["pinch_off"] + 0.5, s["pinch_off"]   # fades as soon as the thumb heads in
    k = min(max((clf.p_idx - none) / (full - none), 0.0), 1.0)
    # Only a straight finger steers: folding it down to pinch must not drag the cursor.
    straight = min(max((clf.bends[0] - 0.8) / 0.15, 0.0), 1.0)
    return s.get("finger_weight", 0.6) * k * straight


def pointer_delta(dx, dy, dt, s, screen_w, aspect):
    """Trackpad mode: hand movement (normalized frame units) -> cursor pixels.

    Like a laptop touchpad, the gain grows with speed (pointer acceleration):
    slow movement is precise, a quick flick crosses the screen. Gain is expressed in
    screen widths per camera-frame width, the same on both axes.
    """
    dy *= aspect                      # frame height is shorter than its width
    dist = math.hypot(dx, dy)
    v = dist / dt                     # frame widths per second
    dead = s.get("pointer_jitter", 0.02)
    if v < dead:
        return 0.0, 0.0
    soft = min((v - dead) / (2 * dead), 1.0)  # fade in gently above the jitter level
    accel = 1 + s.get("acceleration", 2.0) * min(v / 0.5, 2.5)
    gain = s.get("sensitivity", 2.0) * screen_w * accel * soft
    return dx * gain, dy * gain


def finger_states(lm):
    """[thumb, index, middle, ring, pinky] extended? Rotation-independent."""
    size = hand_size(lm)
    states = []
    # Thumb: tip clearly away from the index knuckle and further out than its IP joint.
    thumb_out = _d(lm[4], lm[5]) / size > 0.5 and _d(lm[4], lm[17]) > _d(lm[3], lm[17]) * 1.05
    states.append(thumb_out)
    for tip, pip in zip(TIPS[1:], PIPS[1:]):
        states.append(_d(lm[tip], lm[WRIST]) > _d(lm[pip], lm[WRIST]) * 1.12)
    return states


PATTERNS = {
    (0, 0, 0, 0, 0): "fist",
    (1, 1, 1, 1, 1): "open_palm",
    (0, 1, 1, 1, 1): "four",
    (0, 1, 0, 0, 0): "point",
    (1, 1, 0, 0, 0): "L",
    (0, 1, 1, 0, 0): "peace",
    (1, 1, 1, 0, 0): "peace",
    (0, 1, 1, 1, 0): "three",
    (0, 1, 0, 0, 1): "rock",
    (1, 0, 0, 0, 1): "call",
    (1, 1, 0, 0, 1): "love",
    (0, 0, 0, 0, 1): "pinky",
}


FINGER_JOINTS = [(5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20)]


def _d3(a, b):
    return math.dist(a, b)


def _cos(a, b, c, d):
    """Cosine of the angle between vectors a->b and c->d (1 = straight finger)."""
    u = [b[i] - a[i] for i in range(3)]
    v = [d[i] - c[i] for i in range(3)]
    nu, nv = math.hypot(*u), math.hypot(*v)
    if nu < 1e-9 or nv < 1e-9:
        return 0.0
    return sum(x * y for x, y in zip(u, v)) / (nu * nv)


def finger_states_3d(wl, prev=None):
    """Finger states from MediaPipe's metric 3D 'world' landmarks.

    A finger pointing at the camera looks short in the 2D picture and used to read as
    curled; its 3D bend angle doesn't change. Hysteresis keeps borderline fingers from
    flickering between frames."""
    states = []
    size = max(_d3(wl[0], wl[9]), 1e-6)
    # Thumb: out = away from the index knuckle AND not lying against the curled
    # fingers. A thumb tucked across a fist sits a few cm in front of the knuckles,
    # so distance from the knuckle alone isn't enough in 3D.
    thumb_far = _d3(wl[4], wl[5]) / size
    near_fingers = min(_d3(wl[4], wl[j]) for j in (10, 11, 12, 14, 15, 16)) / size
    thumb_straight = _cos(wl[2], wl[3], wl[3], wl[4])
    was = prev[0] if prev else False
    states.append(thumb_far > (0.45 if was else 0.55) and near_fingers > (0.3 if was else 0.38)
                  and thumb_straight > (0.3 if was else 0.5))
    for k, (mcp, pip, dip, tip) in enumerate(FINGER_JOINTS, start=1):
        bend = _cos(wl[mcp], wl[pip], wl[dip], wl[tip])
        was = prev[k] if prev else False
        states.append(bend > (0.2 if was else 0.45))
    return states


class IntentGate:
    """Tells a deliberate gesture from a hand that just happens to be in view.

    Measured on the user's accidental triggers: a hand coming into view is usually
    already in some shape (a loose fist, an open hand) and that shape fired at once;
    clicks fired 0.05 s after the hand appeared. People *form* a gesture: the hand is in
    view first, in some other shape, and then changes into it. So:
    - nothing clicks until the hand has been in view for ARRIVE_S;
    - a command gesture counts only if, since the hand arrived, it was first seen
      holding some other shape for at least FORM_S."""

    ARRIVE_S = 0.3     # hand in view this long before it may click
    FORM_S = 0.2       # another shape held this long before a command gesture
    GONE_S = 0.3       # hand missing this long: it left (the next one is a new arrival)

    def __init__(self):
        self.arrived = None
        self.gone = None
        self.pose, self.pose_t = "-", 0.0
        self.formed = set()      # shapes held for FORM_S since the hand arrived

    def update(self, now, raw, present):
        if not present:
            self.gone = self.gone or now
            if now - self.gone > self.GONE_S:
                self.arrived, self.formed, self.pose = None, set(), "-"
            return
        self.gone = None
        if self.arrived is None:
            self.arrived, self.pose, self.pose_t = now, raw, now
        if raw != self.pose:
            self.pose, self.pose_t = raw, now
        elif now - self.pose_t >= self.FORM_S:
            self.formed.add(raw)

    def settled(self, now):
        return self.arrived is not None and now - self.arrived >= self.ARRIVE_S

    def formed_into(self, *gestures):
        """Was the hand seen holding some other shape first?"""
        return bool(self.formed - set(gestures))


PINCH_REOPEN = 0.09  # how far a pinch must open (or close again) relative to its extreme


class BuiltinClassifier:
    def __init__(self):
        self.pinching = False
        self.pinching_mid = False
        self.fingers = [False] * 5
        self.p_idx = None
        self.p_ext = None    # tightest pinch while pinched / widest opening since release
        self.pinch_age = 0   # frames the current pinch has lasted
        self.apart_age = 99  # frames since thumb and index were clearly apart
        self.folded = False  # the current pinch was made with the index already folded
        self.rel_age = 99    # frames since the last pinch let go
        self.bends = [1.0] * 4
        self.thumb_across = None   # with four fingers up: where the thumb tip sits (see classify)
        self.flat = False          # 3D finger guess overruled by the flat picture this frame
        self.up = (0.0, -1.0)      # which way is "up" for you in the picture (your head's way)

    def _pinch_state(self, p, pinch_on, pinch_off):
        """Pinch with relative hysteresis: a quick tap-tap never opens the fingers wide,
        so besides the fixed thresholds a pinch also lets go once it opens clearly from
        its tightest point, and closes again once it narrows clearly from its widest."""
        if self.pinching:
            self.pinch_age += 1
            self.p_ext = min(self.p_ext, p)
            # The early (relative) release is only for quick taps: during a longer pinch
            # (a drag, e.g. selecting text) fingers loosen a little as the hand moves, and
            # that must not drop what you're dragging.
            quick = self.pinch_age <= 6
            if p > pinch_off or (quick and p > pinch_on and p > self.p_ext + PINCH_REOPEN):
                self.p_ext = p
                self.rel_age = 0
                return False
            return True
        self.rel_age += 1
        self.p_ext = p if self.p_ext is None else max(self.p_ext, p)
        # The second tap of a double-tap comes right after the first, with the fingers
        # only half open between them: let it close again a little more easily.
        again = PINCH_REOPEN if self.rel_age > 10 else 0.07
        if p < pinch_on and (p < pinch_on - PINCH_REOPEN or p < self.p_ext - again):
            self.p_ext = p
            self.pinch_age = 0
            return True
        return False

    def classify(self, lm, pinch_on, pinch_off, wl=None):
        """lm: normalized image landmarks; wl: optional 3D world landmarks (metres)."""
        size = hand_size(lm)
        if wl:
            # Real 3D fingertip distances: a thumb that only *looks* close to the index
            # finger in the picture (but is in front of or behind it) isn't a pinch.
            s3 = max(_d3(wl[0], wl[9]), 1e-6)
            p_idx = _d3(wl[4], wl[8]) / s3
            p_mid = _d3(wl[4], wl[12]) / s3
            mid_reach = _d3(wl[12], wl[0]) / s3 > 1.15
        else:
            p_idx = _d(lm[4], lm[8]) / size
            p_mid = _d(lm[4], lm[12]) / size
            mid_reach = _d(lm[12], lm[0]) / size > 1.15
        self.p_idx = p_idx
        idx_close = self._pinch_state(p_idx, pinch_on, pinch_off)
        # A thumb tucked against a curled middle finger is not a pinch: the middle
        # finger must reach out from the palm to meet the thumb. Right-click is the
        # costliest mistake (a menu pops up), so it has to close further to start.
        mid_close = mid_reach and p_mid < (pinch_off if self.pinching_mid else pinch_on * 0.85)
        if wl and mid_close:
            # Pointing with the thumb tucked over the curled middle finger looked like a
            # middle pinch (right-click). Measured: a pointing middle finger bends to about
            # -0.5 (1 = straight). Same rule as the index pinch: start only with the middle
            # finger a little open, then hold however far it folds.
            mbend = _cos(wl[9], wl[10], wl[11], wl[12])
            mid_close = mbend > (-0.3 if self.pinching_mid else 0.05)
        touching = idx_close
        # frames since the thumb and index were clearly apart (fingers coming together)
        self.apart_age = 0 if p_idx > pinch_on + 0.12 else self.apart_age + 1
        if wl and idx_close:
            # In a fist the thumb often rests right on the curled index fingertip, which
            # looks just like a pinch. Measured on the user's resting fist, the index
            # finger's bend (1 = straight) never rose above 0.01; their real pinches start
            # at about 0.1 and then fold further. So a pinch normally *starts* with the
            # finger a little open (> 0.05), and once started it holds however far it folds.
            # A pinch made with the finger already folded (a hooked index meeting the thumb)
            # counts too, if it's deliberate: fingertips pressed tip to tip (resting fists
            # measured 0.41 at their closest) and brought together just now, or the second
            # tap of a double-tap. A resting fist does neither.
            bend = _cos(wl[5], wl[6], wl[7], wl[8])
            if self.pinching:
                idx_close = bend > -0.3 or self.folded
            else:
                self.folded = (bend <= 0.05 and p_idx < 0.22
                               and (self.apart_age <= 12 or self.rel_age <= 15))
                idx_close = bend > 0.05 or self.folded
        if idx_close and mid_close:  # both touching: the closer one wins
            idx_close, mid_close = p_idx <= p_mid, p_mid < p_idx
        self.pinching, self.pinching_mid = idx_close, mid_close
        thumb_was = self.fingers[0]
        f = finger_states_3d(wl, self.fingers) if wl else finger_states(lm)
        self.flat = False
        if wl:
            # MediaPipe's 3D guess sometimes straightens fingers that are curled toward the
            # camera: the user's thumbs-up read as all four fingers straight (an open hand).
            # In the flat picture those fingertips sit right by the knuckles. Fingers can
            # point at the camera one at a time (pointing), but three or more "straight"
            # fingers that all look folded in the picture means the 3D guess is wrong.
            f2 = finger_states(lm)
            if sum(f[1:]) >= 3 and not any(f2[1:]):
                f = [f2[0] or f[0]] + f2[1:]
                self.flat = True
        self.thumb_across = None
        if wl and all(f[1:]):
            # Four fingers up: the thumb test above looks for a thumb lying against curled
            # fingers, so a thumb folded onto the palm under straight fingers read as "out"
            # and four fingers came out as an open hand. Instead, measure where the thumb
            # tip sits along the line of knuckles, index (0) to pinky (1): out to the side
            # is below 0, folded onto the palm is above it.
            ax = [wl[17][i] - wl[5][i] for i in range(3)]
            n2 = sum(x * x for x in ax) or 1e-9
            across = sum((wl[4][i] - wl[5][i]) * ax[i] for i in range(3)) / n2
            self.thumb_across = across
            f[0] = across < (-0.2 if thumb_was else -0.3)
        self.fingers = f
        if wl:
            self.bends = [_cos(wl[a], wl[b], wl[c], wl[d]) for a, b, c, d in FINGER_JOINTS]
        if self.pinching:
            return "ok" if f[2] and f[3] and f[4] else "pinch"
        if self.pinching_mid:
            # index clearly straight, ring and pinky clearly curled
            if f[1] and not f[3] and not f[4] and (not wl or (self.bends[0] > 0.6 and self.bends[2] < 0.3)):
                return "pinch_middle"
            return None
        key = tuple(int(x) for x in f)
        if key == (1, 0, 0, 0, 0):
            if wl and not self.flat and max(self.bends) > 0.2:  # a finger half open: not a clean thumbs up/down
                return None
            if touching:    # thumb on the index finger: a pinch in progress, never a thumbs up
                return None
            # "Up" is toward your head, not the top of the picture: lying down with the
            # laptop tilted, a thumbs-up points sideways in the picture.
            ux, uy = self.up
            dy = -((lm[4][0] - lm[2][0]) * ux + (lm[4][1] - lm[2][1]) * uy) / size
            # The thumb must stand clearly up (or down): a relaxed fist resting on its side
            # with the thumb loosely out is the commonest idle hand, and isn't a request.
            if dy < -0.5:
                return "thumbs_up"
            if dy > 0.5:
                return "thumbs_down"
            return None
        return PATTERNS.get(key)


def features(lm, handedness="Right"):
    """Wrist-relative, size-normalized landmarks; left hands mirrored to look like right."""
    a = np.asarray(lm, dtype=np.float32)
    a = a - a[0]
    a /= hand_size(lm)
    if handedness == "Left":
        a[:, 0] *= -1
    a[:, 2] *= 0.5  # depth from a single webcam is noisy; weight it down
    return a.flatten().tolist()


class CustomClassifier:
    """Nearest-neighbour over recorded samples: RMS per-landmark distance, so a few
    clearly different fingers count for more than many slightly different joints."""

    def __init__(self):
        self.names, self.mat = [], None
        self.version = -1

    def rebuild(self, custom, version):
        names, rows = [], []
        for name, samples in custom.items():
            for s in samples:
                names.append(name)
                rows.append(s)
        self.names = names
        self.mat = np.asarray(rows, dtype=np.float32).reshape(len(rows), 21, 3) if rows else None
        self.version = version

    def classify(self, feat, threshold, active=None):
        """Best match under `threshold`. `active`: names that do something; the others are
        skipped so an unused taught gesture can't swallow built-in ones."""
        if self.mat is None:
            return None, None
        q = np.asarray(feat, dtype=np.float32).reshape(1, 21, 3)
        dist = np.sqrt((np.linalg.norm(self.mat - q, axis=2) ** 2).mean(axis=1))
        if active is not None:
            dist = np.where([n in active for n in self.names], dist, np.inf)
        i = int(dist.argmin())
        best = float(dist[i])
        if not np.isfinite(best):
            return None, None
        # Ambiguous between two of your gestures: neither.
        others = dist[[n != self.names[i] for n in self.names]] if len(set(self.names)) > 1 else np.array([])
        if others.size and np.isfinite(others.min()) and others.min() < best * 1.15:
            return None, best
        return (self.names[i] if best < threshold else None), best


class Stabilizer:
    """Turns noisy per-frame labels into start/end events."""

    def __init__(self):
        self.current = None
        self.since = 0.0
        self.candidate = None
        self.count = 0

    def update(self, label, stable_frames, release_frames, now, steady=True):
        """A new gesture needs `stable_frames` in a row; losing the hand needs `release_frames`.

        While the hand is moving fast (`steady` False) a new gesture can't start: fingers
        blur and pass through other shapes on the way between two poses."""
        if label == self.current:
            self.candidate, self.count = None, 0
            return []
        if label is not None and not steady:
            self.candidate, self.count = None, 0
            return []
        if label == self.candidate:
            self.count += 1
        else:
            self.candidate, self.count = label, 1
        needed = stable_frames if label is not None else release_frames
        if self.count < needed:
            return []
        events = []
        if self.current is not None:
            events.append(("end", self.current))
        self.current, self.since = label, now
        self.candidate, self.count = None, 0
        if label is not None:
            events.append(("start", label))
        return events

    def force_end(self):
        ev = [("end", self.current)] if self.current is not None else []
        self.current, self.candidate, self.count = None, None, 0
        return ev


class SwipeDetector:
    """Fast, straight move of an open hand.

    Guards against the usual accidents: the hand must first be shown open and fairly
    still (armed) — raising a hand into view or dropping it to rest isn't a swipe — the
    path must be straight, and the hand must still be in view just after the move."""

    ARM_S = 0.25        # open and calm this long before a swipe can start
    CALM = 0.35         # frame widths/s that still count as calm
    CONFIRM_S = 0.12    # hand must still be seen this long after the move

    def __init__(self):
        self.hist = deque()
        self.cooldown_until = 0.0
        self.calm_since = None
        self.pending = None   # (name, time detected)

    def _reset(self):
        self.hist.clear()
        self.calm_since = None

    def update(self, pos, label, s, now):
        """pos is the palm anchor in normalized frame coords, or None."""
        if self.pending:
            name, t = self.pending
            if pos is None:                 # hand left the picture: it was dropped, not swiped
                self.pending = None
            elif now - t >= self.CONFIRM_S:
                self.pending = None
                self.cooldown_until = now + s["swipe_cooldown_ms"] / 1000
                return name
            return None
        # mid-swipe the blurred hand often reads as no shape at all: that's fine
        if pos is None or (label not in s["swipe_gestures"] and not (label is None and self.hist)):
            self._reset()
            return None
        win = s["swipe_window_ms"] / 1000
        if self.hist:
            pt, pp = self.hist[-1]
            v = math.hypot(pos[0] - pp[0], pos[1] - pp[1]) / max(now - pt, 1e-3)
            if v < self.CALM:
                if self.calm_since is None:
                    self.calm_since = now
            elif self.calm_since is not None and now - self.calm_since < self.ARM_S:
                self.calm_since = None      # moving before it was armed
        self.hist.append((now, pos))
        while len(self.hist) > 2 and now - self.hist[0][0] > win:
            self.hist.popleft()
        armed = self.calm_since is not None and self.calm_since <= now - self.ARM_S
        if now < self.cooldown_until or len(self.hist) < 3 or not armed:
            return None
        dx = pos[0] - self.hist[0][1][0]
        dy = pos[1] - self.hist[0][1][1]
        path = sum(math.hypot(b[1][0] - a[1][0], b[1][1] - a[1][1])
                   for a, b in zip(self.hist, list(self.hist)[1:]))
        straight = math.hypot(dx, dy) / max(path, 1e-6) > 0.8
        dist = s["swipe_distance"]
        name = None
        if straight and abs(dx) > dist and abs(dx) > 2 * abs(dy):
            name = "swipe_right" if dx > 0 else "swipe_left"
        elif straight and abs(dy) > dist * 0.8 and abs(dy) > 2.5 * abs(dx):
            name = "swipe_down" if dy > 0 else "swipe_up"
        if name:
            self.pending = (name, now)
            self._reset()
        return None


class OneEuro:
    """One Euro filter: smooth when slow, responsive when fast."""

    def __init__(self, min_cutoff=1.0, beta=5.0, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = None
        self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def reset(self):
        self.x = self.dx = self.t = None

    def __call__(self, x, t):
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(t - self.t, 1e-3)
        self.t = t
        dx = (x - self.x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self.dx = a_d * dx + (1 - a_d) * self.dx
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        a = self._alpha(cutoff, dt)
        self.x = a * x + (1 - a) * self.x
        return self.x


def now():
    return time.perf_counter()
