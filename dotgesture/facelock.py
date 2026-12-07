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
        img = cv2.resize(frame, (self.W, self.H))
        _, found = self.det.detect(img)
        found = [] if found is None else sorted(found, key=lambda f: -f[2] * f[3])[:4]
        if len(found):
            self.faces = [(f[0] / self.W, f[1] / self.H, f[2] / self.W, f[3] / self.H) for f in found]
            self.faces_t = now
        if self.teach:
            if len(found) == 1:
                self.teach["feats"].append(self._feature(frame, found[0]))
            elif len(found) > 1:
                self.teach["crowd"] += 1
            if now > self.teach["end"]:
                self._finish_teach()
            return
        self.allowed = [a for a in self.allowed if now - a[1] < self.STAY_S]
        if not (check_owner and self.people and self.rec is not None):
            return
        for f in found:
            box = (f[0] / self.W, f[1] / self.H, f[2] / self.W, f[3] / self.H)
            name, sim = self._who(self._feature(frame, f))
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

    def _feature(self, frame, face):
        # found on the small copy; cut out of the full-size frame for a sharper face
        sx, sy = frame.shape[1] / self.W, frame.shape[0] / self.H
        f = face.copy()
        f[0:14:2] *= sx
        f[1:14:2] *= sy
        crop = self.rec.alignCrop(frame, f)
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

    def hand_at_face(self, lm, now):
        """A hand resting on a face or head: mostly inside that head's area, and about
        as big as the face (a hand held up toward the camera looks bigger)."""
        if now - self.faces_t > self.KEEP_S:
            return False
        size = math.dist(lm[0][:2], lm[9][:2])
        for x, y, w, h in self.faces:
            x0, x1 = x - 0.35 * w, x + 1.35 * w          # cheeks and ears
            y0, y1 = y - 0.7 * h, y + 1.3 * h            # top of the head to the chin
            inside = sum(1 for p in lm if x0 <= p[0] <= x1 and y0 <= p[1] <= y1) / len(lm)
            if inside >= 0.6 and size < 1.1 * h:
                return True
        return False


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    iw = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = iw * ih
    return inter / (aw * ah + bw * bh - inter or 1e-9)
