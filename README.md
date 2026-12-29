# DotGesture

Control your Windows laptop with hand gestures through the webcam. Teach it your own gestures, map any gesture to any action, and give each app its own profile. Everything runs locally: no video is saved or sent anywhere.

See [REVIEW.md](REVIEW.md) for the market review and why it's designed this way.

## Run

Either way works, and they don't conflict. Opening it a second time just brings the open window forward.

- **From the DotDeck dashboard:** open DotDeck and press **Start** on the **Gesture control** card. The card shows whether the camera is watching, the current gesture and which app profile is active. Its buttons are Show window, Hide window, Pause / resume gestures and Camera on / off. **Stop** closes DotGesture and releases the camera. Turn on "Start automatically with DotDeck" to have it ready at sign-in, and "Open the window when it starts" if you want the window as well (by default it starts in the tray).
- **On its own:** double-click **DotGesture.bat**.

The window is a clean, dark panel shown in a Brave app window, or Microsoft Edge where Brave is missing (no tabs or address bar). It is served by DotGesture itself on `127.0.0.1` with a random key, so other web pages can't control it. DotGesture starts in the **system tray**, without a window: click its tray icon to open the window, or right-click it for Open, Pause / resume, Camera on / off and Quit. Closing the window keeps DotGesture running in the tray. Windows 11 first puts new tray icons behind the **^** arrow; drag the DotGesture icon onto the taskbar to keep it in view. **Quit DotGesture** is also at the bottom of the window's sidebar. Keys 1–5 switch between the screens.

The first run sets up Python packages, and the first camera start downloads Google's hand model (about 8 MB) into `models/`.

## Install on another PC

Download `DotGesture-Setup.exe` (about 100 MB) from this repository's **Releases** page (or copy `dist\DotGesture-Setup.exe` after a build) to the other PC and run it. No admin rights or Python are needed, and nothing is downloaded: the hand model is included. It installs to `%LocalAppData%\Programs\DotGesture`, adds a Start menu shortcut (desktop and "start with Windows" are optional), and appears in **Settings → Apps**, where you can uninstall it. Settings and taught gestures live in `%APPDATA%\DotGesture`; the uninstaller asks whether to keep them.

The exe isn't code-signed, so Windows SmartScreen may say "Windows protected your PC" the first time: click **More info → Run anyway**.

Silent install: `DotGesture-Setup.exe /S [/D=folder] [/NODESKTOP]`.

To build from a fresh clone: `py -3.14 -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt pyinstaller`, then `.venv\Scripts\python.exe packaging\build.py` (about 2 minutes; `--setup-only` rebuilds just the installer).

## Use

- **Air mouse (trackpad mode):** point with your index finger (or make an L) and move your hand. It behaves like a laptop touchpad: slow moves are precise, and a quick flick of about 10 cm crosses the screen. To reposition your hand without moving the cursor, curl your index finger (or open your hand), move, and point again, like lifting a mouse. Adjust **Cursor speed** on the Live screen. **Settings** has steadiness, flick boost and pinch sensitivity; **Settings → Advanced** has every number, including the older *absolute* mode (a box in the camera view maps to the screen).
- **Click:** a quick thumb-and-index pinch. **Drag:** pinch and hold, move, then release. **Right-click:** pinch thumb to middle finger.
- **Scroll:** show a peace sign, then move your hand up or down. The further you move, the faster it scrolls.
- **Switch apps:** hold your open hand (all five fingers) still for half a second: every open app is shown, with your previous app selected. Slide your hand left or right to move the selection, then make a fist to switch to it. Take your hand out of view to cancel. A quick sweep of the open hand is still a swipe (Back/Forward).
- **Four fingers (thumb tucked), like a touchpad:** hold the pose still a moment, then move it. **Up:** Task View, every open window (Win+Tab). **Down:** show the desktop (Win+D). **Sideways:** switch virtual desktops; the desktops follow your hand, so slide left for the desktop on the right. Each hand-width (about a ninth of the camera view) is one desktop, so a long slide crosses several. Up/down works once per pose. If the thumb is misread as up mid-move, that's fine. Turn it off with `"desktop_slide": false` in config.json.
- **Back / Forward:** make the two-finger (peace) sign, hold it a moment, then flick it sideways. Like a touchpad, the page follows your fingers: flick right to go back, flick left to go forward. Works in browsers and File Explorer. Moving the same sign up or down still scrolls.
- **Move a window:** point at its title bar, then close your whole hand into a fist: that grabs the window. Move your fist to carry it, open your hand to drop it. A fist anywhere else is play/pause as before.
- **Zoom (two hands):** point the cursor at what you want to zoom, then pinch with both hands and move them apart to zoom in, together to zoom out (Ctrl + mouse wheel: works in Photos, browsers and most viewers). Let go of either pinch to stop. Pinch with one hand and move to pan a zoomed photo.
- **Screenshot (two hands):** make an L with both hands, like framing a photo, and hold it for half a second: Win+Shift+S opens the snipping tool. One per pose; lower your hands to take another.
- **Pause everything:** hold the shaka/"call me" hand for 1 second. Do it again to resume, or use the Pause button.
- The full default list is in REVIEW.md, and everything can be changed on the **Gestures** screen: click a gesture to change what it does, or **+ Add**. **Try it** runs the action after 2 s so you can check it first.

### Teach your own gesture
Open **My gestures** and follow the three numbered steps:
1. Type a name.
2. Press **Record** and hold the pose: 2 s to get ready, then 3 s of recording.
3. Pick what it does. This opens by itself when recording succeeds.

If your pose looks like a built-in one, DotGesture tells you, and yours takes priority. The ↻ button records a gesture again, which helps one that's hard to trigger. **Open something → Pick an app…** lists every installed app, Store apps included.

### If it seems frozen
It's probably **paused**: holding the shaka (thumb + pinky) for 1.5 s toggles pause. A red "Gestures paused" badge shows in the bottom-right corner while paused. Click it to resume.

### Gestures for one app
On the **Gestures** screen press **+ For one app** and choose the program (apps you used recently are listed first) or type its file name, e.g. `spotify.exe`. Mappings in that profile replace the default ones only while that app is in front. Profiles are included for Brave, Chrome, Edge and PowerPoint, where swipes change tabs or slides.

### Action types
| Action | Value |
|---|---|
| hotkey | `ctrl+shift+t`, `win+d`, `volumeup`, `playpause`, `f5` … |
| key_hold | key held down while the gesture is held, e.g. `shift` |
| mouse | `left:click`, `left:double`, `left:drag`, `left:click_drag`, `right:click` |
| scroll | (none) move your hand up/down |
| type | any text, including emoji |
| launch | app, file, folder or URL. If that app is already open, its window is brought to the front instead of opening a new one; pressing again while it's in front steps through its windows |
| app_switch | (no value) hold still to show all apps, slide left/right to choose, fist to switch |
| pause | (none) |
| none | switches a gesture off (useful in an app profile) |

Triggers: **tap** fires once, **hold** fires after holding (per-mapping hold time is allowed), **repeat** keeps firing while held.

## Tips
- Light from the front works best. Keep your hand 30–70 cm from the camera.
- **Double-click:** pinch twice. The second pinch can come up to 0.7 s after the first one lets go (setting *Second tap within this long*), and it lands exactly on the first click's spot.
- **Accidental moves are ignored:** a hand that comes into view already in a shape (a resting fist, a raised open hand) doesn't trigger anything, and nothing clicks in the first 0.3 s after your hand appears. To use a command gesture, have your hand in view in another shape first, then make the gesture. Four-finger slides don't need this: just hold four fingers still for a moment, then slide. A hand resting on your face or head is ignored too: DotGesture finds where your head is with OpenCV's built-in face finder, on this PC only; it keeps nothing but that rectangle's position in memory and never saves or sends any picture.
- Untick **Show camera picture** to save a little CPU. Gestures keep working, and **Show picture** brings it back. The picture is only sent while the Live or My gestures screen is visible. The camera also drops to about 6 fps when no hand is visible.
- DotGesture asks Windows not to slow it down when another app is in front (it opts out of Efficiency mode and raises its priority a little), so gestures work the same over a browser or video player.
- **Face lock (Settings):** type a name, press **Add face** and have that person look at the camera alone for 5 s; add as many people as you like, then turn on **Only added people**. Gestures then work only while an added person is in view, and each hand belongs to the face it is nearest to, so someone not added sitting next to you can't take over. Recognition uses OpenCV's YuNet and SFace models in `models/`, all on this PC; faces are saved as numbers only (`owner_face.json`, never a picture) and **Remove** deletes a person. It stops other people using gestures; it is not a password.
- Settings live in `config.json` and taught gestures in `custom_gestures.json`.

## License

MIT, see [LICENSE](LICENSE). The models in `models/` belong to their authors: `hand_landmarker.task` (Google MediaPipe, Apache 2.0), `face_detection_yunet_2023mar.onnx` (OpenCV Zoo, MIT) and `face_recognition_sface_2021dec.onnx` (OpenCV Zoo, Apache 2.0).
