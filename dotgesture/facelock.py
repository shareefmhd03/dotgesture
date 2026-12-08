"""Face lock: gestures work only for the people whose faces were added.

Everything runs on this PC with OpenCV's own models (YuNet finds faces, SFace turns a
face into 128 numbers). Adding a person saves only those numbers, never a picture, to
owner_face.json in the app's own folder; removing a person deletes theirs. Nothing is
sent anywhere.

This keeps other people from controlling the PC with gestures. It is not a password: a
good photo of an added person might pass, and the keyboard and mouse work as always."""
import json
import math
import os

import cv2
import numpy as np

from .config import APP_DIR, RES_DIR

DET_MODEL = "face_detection_yunet_2023mar.onnx"
REC_MODEL = "face_recognition_sface_2021dec.onnx"
OWNER_PATH = os.path.join(APP_DIR, "owner_face.json")


def _model(name):
    for d in (os.path.join(RES_DIR, "models"), os.path.join(APP_DIR, "models")):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


class FaceGuard:
    W, H = 320, 240        # faces are looked for on a small copy of the frame
    EVERY_S = 0.5          # how often, with a hand around (every 2 s otherwise)
    TEACH_EVERY_S = 0.2
    TEACH_S = 5.0
    MATCH = 0.40           # cosine similarity: SFace's own "same person" line is 0.363
    MATCH_SAME_SPOT = 0.28  # looser for a face where an added person just was (hand partly over it)
    STAY_S = 4.0           # an added person counts as present this long after the last good look
    KEEP_S = 8.0           # face rectangles used for "hand at your face" stay this long

    def __init__(self, log):
        self.log = log
        self.det = self.rec = None
        try:
            d, r = _model(DET_MODEL), _model(REC_MODEL)
            if d:
                self.det = cv2.FaceDetectorYN.create(d, "", (self.W, self.H), 0.7, 0.3, 50)
            if r:
                self.rec = cv2.FaceRecognizerSF.create(r, "")
        except Exception as ex:
            log(f"Face models could not be loaded: {ex}")
        self.people = self._load()              # [{"name": str, "feats": [np.array]}]
        self.faces, self.faces_t = [], -100.0   # [(x, y, w, h)] normalized, latest look
        self.allowed = []                        # [[box, time, name]] recognised added people
        self.last = -100.0
        self.ang = 0                             # turn (degrees) that last found a face
        self.last_ratio = None                   # hand / face size the last time a hand was at the face
        self.up, self.up_t = (0.0, -1.0), -100.0  # head's "up" in the picture, from the face
        self.teach = None                        # {"end", "name", "feats", "crowd"} while adding
        self.result = None                       # outcome of the last adding, for the window

    # ---- the list of added people ------------------------------------------------------
    def _load(self):
        try:
            with open(OWNER_PATH, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return []
        if "features" in d:                      # first version: one face, no name
            d = {"people": [{"name": "Me", "features": d["features"]}]}
        return [{"name": p["name"], "feats": [np.array(v, dtype=np.float32) for v in p["features"]]}
                for p in d.get("people", []) if p.get("features")]

    def _save(self):
        if not self.people:
            try:
                os.remove(OWNER_PATH)
            except FileNotFoundError:
                pass
            return
        tmp = OWNER_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"people": [{"name": p["name"],
                                   "features": [[round(float(x), 6) for x in v] for v in p["feats"]]}
                                  for p in self.people]}, f)
        os.replace(tmp, OWNER_PATH)

    @property
    def available(self):
        return self.det is not None and self.rec is not None

    @property
    def enrolled(self):
        return bool(self.people)

    @property
    def names(self):
        return [p["name"] for p in self.people]

    def forget(self, name=None):
        """Remove one person, or everyone when no name is given."""
        before = len(self.people)
        self.people = [p for p in self.people if name is not None and p["name"] != name]
        self.allowed = [a for a in self.allowed if a[2] in self.names]
        self._save()
        if len(self.people) < before:
            self.log(f"Removed {name}'s face" if name else "Removed every face")

    def start_teach(self, now, name="Me"):
        if not self.available:
            self.result = {"ok": False, "msg": "The face models are missing."}
            return False
        self.teach = {"end": now + self.TEACH_S, "name": name, "feats": [], "crowd": 0}
        self.result = None
        self.log(f"Learning {name}'s face: look at the camera for 5 seconds")
        return True

    def _finish_teach(self):
        t, self.teach = self.teach, None
        feats, name = t["feats"], t["name"]
        if len(feats) < 6:
            msg = ("Two or more faces were in view: only the person being added should be in the picture."
                   if t["crowd"] > len(feats) else
                   "I couldn't see the face clearly. Face the camera with some light on it.")
            self.result = {"ok": False, "msg": msg}
            self.log("Adding a face failed: " + msg)
            return
        keep = feats[:: max(1, len(feats) // 12)][:12]   # a spread of looks, not 25 near-copies
        self.people = [p for p in self.people if p["name"] != name] + [{"name": name, "feats": keep}]
        self._save()
        self.result = {"ok": True, "msg": f"Done: {name} can now use gestures when Face lock is on."}
        self.log(f"Learned {name}'s face ({len(keep)} looks)")

    # ---- per frame -------------------------------------------------------------------
    def update(self, frame, now, idle=False, check_owner=False):
        if self.det is None:
            return
        every = self.TEACH_EVERY_S if self.teach else (2.0 if idle else self.EVERY_S)
        if now - self.last < every:
            if self.teach and now > self.teach["end"]:
                self._finish_teach()
            return
        self.last = now
        found = self._find(frame)          # [(row in the camera's small copy, ...)]
        if len(found):
            self.faces = [_box(f, self.W, self.H) for f in found]
            self.faces_t = now
            self.up, self.up_t = _head_up(found[0], self.W, self.H), now
        if found and (self.teach or (check_owner and self.people)):
            turned, M = _turn(frame, self.ang)   # the face upright again, full size, for recognising
            sx, sy = frame.shape[1] / self.W, frame.shape[0] / self.H
        if self.teach:
            if len(found) == 1:
                self.teach["feats"].append(self._feature(turned, M, sx, sy, found[0]))
            elif len(found) > 1:
                self.teach["crowd"] += 1
            if now > self.teach["end"]:
                self._finish_teach()
            return
        self.allowed = [a for a in self.allowed if now - a[1] < self.STAY_S]
        if not (check_owner and self.people and self.rec is not None):
            return
        for f, box in zip(found, self.faces):
            name, sim = self._who(self._feature(turned, M, sx, sy, f))
            prev = next((a for a in self.allowed if _overlap(box, a[0]) > 0.3), None)
            if sim >= self.MATCH or (prev and sim >= self.MATCH_SAME_SPOT):
                if prev:
                    prev[0], prev[1] = box, now
                    if sim >= self.MATCH:
                        prev[2] = name
                else:
                    self.allowed.append([box, now, name])
            elif prev and sim < 0.2:
                self.allowed.remove(prev)       # clearly someone else sitting there now

    TURNS = (0, 90, -90, -180, 45, -45, 135, -135)

    def _find(self, frame):
        """Faces in the frame, also turned sideways, upside down or half-way when none
        is upright (the laptop tilted while lying down). Each face comes back as YuNet's
        row of numbers, but in the camera's own small-copy pixels (upright or not)."""
        small = cv2.resize(frame, (self.W, self.H))
        best = None                      # (score, angle, matrix, faces)
        near = [self.ang, _wrap(self.ang + 45), _wrap(self.ang - 45)]
        for group in (near, [a for a in self.TURNS if a not in near]):
            for ang in group:
                img, M = _turn(small, ang)
                self.det.setInputSize((img.shape[1], img.shape[0]))
                _, found = self.det.detect(img)
                if found is None or not len(found):
                    continue
                # The right turn shows an upright face and scores about 0.9; a turn 45 or
                # more degrees off can still report a face, but scores clearly lower.
                score = float(max(found, key=lambda x: x[2] * x[3])[14])
                if best is None or score > best[0]:
                    best = (score, ang, M, found)
            if best is not None and best[0] >= 0.85:
                break                    # convincing: no need to try the other turns
        if best is not None:
            _, ang, M, found = best
            self.ang = ang
            inv = cv2.invertAffineTransform(M)
            out = []
            for f in sorted(found, key=lambda x: -x[2] * x[3])[:4]:
                g = f.copy()
                corners = [(f[0], f[1]), (f[0] + f[2], f[1]), (f[0], f[1] + f[3]), (f[0] + f[2], f[1] + f[3])]
                back = [_apply(inv, p) for p in corners]
                xs, ys = [p[0] for p in back], [p[1] for p in back]
                g[0], g[1], g[2], g[3] = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
                for k in range(4, 14, 2):
                    g[k], g[k + 1] = _apply(inv, (f[k], f[k + 1]))
                out.append(g)
            return out
        self.det.setInputSize((self.W, self.H))
        return []

    def _feature(self, turned, M, sx, sy, face):
        """The face's 128 numbers, cut out of the full-size frame turned upright, so the
        face is sharper than in the small copy."""
        g = face.copy()
        for k in range(4, 14, 2):
            g[k], g[k + 1] = _apply(M, (face[k] * sx, face[k + 1] * sy))
        cx, cy = _apply(M, ((face[0] + face[2] / 2) * sx, (face[1] + face[3] / 2) * sy))
        size = max(face[2] * sx, face[3] * sy) * (0.75 if self.ang % 90 else 1.0)
        g[0], g[1], g[2], g[3] = cx - size / 2, cy - size / 2, size, size
        crop = self.rec.alignCrop(turned, g)
        v = self.rec.feature(crop).flatten()
        return v / (np.linalg.norm(v) or 1.0)

    def _who(self, v):
        """(name, similarity) of the closest added person."""
        best = ("", -1.0)
        for p in self.people:
            s = max(float(np.dot(v, o)) for o in p["feats"])
            if s > best[1]:
                best = (p["name"], s)
        return best

    # ---- questions the engine asks -----------------------------------------------------
    def owner_present(self, now):
        return any(now - a[1] < self.STAY_S for a in self.allowed)

    def present_names(self, now):
        return sorted({a[2] for a in self.allowed if now - a[1] < self.STAY_S})

    def hand_is_owners(self, lm, now=None):
        """Does this hand belong to an added person? A hand belongs to the face it is
        nearest to (sideways): someone not added, sitting next to you, can't use theirs.
        With only an added face in view, the hand must be within a couple of face widths
        of it and below its top."""
        boxes = [a[0] for a in self.allowed if now is None or now - a[1] < self.STAY_S]
        wrist = lm[0]
        near = [b for b in boxes if wrist[1] >= b[1] and abs(wrist[0] - (b[0] + b[2] / 2)) <= 2.5 * b[2] + 0.05]
        if not near:
            return False
        mine = min(abs(wrist[0] - (b[0] + b[2] / 2)) for b in near)
        strangers = [f for f in self.faces if all(_overlap(f, b) < 0.3 for b in boxes)]
        if strangers and now is not None and now - self.faces_t < 1.0:
            if any(abs(wrist[0] - (fx + fw / 2)) < mine for fx, fy, fw, fh in strangers):
                return False
        return True

    def head_up(self, now):
        return self.up if now - self.up_t < self.KEEP_S else (0.0, -1.0)

    def hand_at_face(self, lm, now):
        """A hand resting on a face or head: over the face itself (with a little room
        for the forehead and hair), and at the face's distance from the camera. Measured:
        a hand's wrist-to-knuckle length is about half a face box's height at the same
        distance, so a hand held up toward the camera looks clearly bigger than that.
        (The first version used a much bigger area; lying down close to the laptop it
        covered nearly the whole picture and swallowed every hand.)"""
        if now - self.faces_t > self.KEEP_S:
            return False
        size = math.dist(lm[0][:2], lm[9][:2])
        for x, y, w, h in self.faces:
            m = 0.15 * max(w, h)
            x0, x1, y0, y1 = x - m, x + w + m, y - m, y + h + m
            inside = sum(1 for p in lm if x0 <= p[0] <= x1 and y0 <= p[1] <= y1) / len(lm)
            if inside >= 0.6 and size < 0.55 * max(w, h):
                self.last_ratio = size / max(w, h)
                return True
        return False


def _turn(img, ang):
    """The picture turned by `ang` degrees (counter-clockwise), on a canvas big enough
    to hold all of it, and the 2x3 matrix that takes a point there."""
    if not ang:
        return img, np.array([[1.0, 0, 0], [0, 1.0, 0]])
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
    c, s = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(h * s + w * c), int(h * c + w * s)
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, M, (nw, nh)), M


def _wrap(a):
    return (a + 180) % 360 - 180


def _apply(M, p):
    return (M[0, 0] * p[0] + M[0, 1] * p[1] + M[0, 2], M[1, 0] * p[0] + M[1, 1] * p[1] + M[1, 2])


def _box(f, W, H):
    """A face row (camera small-copy pixels) as a box in 0-1 picture coordinates."""
    return (f[0] / W, f[1] / H, f[2] / W, f[3] / H)


def _head_up(f, W, H):
    """Which way is up for this face, in 0-1 picture coordinates: mouth to eyes."""
    dx = ((f[4] + f[6]) - (f[10] + f[12])) / 2 / W
    dy = ((f[5] + f[7]) - (f[11] + f[13])) / 2 / H
    n = math.hypot(dx, dy) or 1.0
    return (dx / n, dy / n)


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    iw = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = iw * ih
    return inter / (aw * ah + bw * bh - inter or 1e-9)
