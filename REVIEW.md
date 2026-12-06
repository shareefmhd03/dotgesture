# Webcam gesture control: market review and design for DotGesture

December 2026. The goal is to control a Windows laptop (Lenovo LOQ 15IRX9, built-in webcam) with hand gestures the user can customize, without buying extra hardware.

## 1. What exists today

| System | Input | What it does well | Where it falls short |
|---|---|---|---|
| **Ultraleap Leap Motion Controller 2 / Hyperion** | Dedicated IR hand-tracking device | Very accurate 3D hand tracking, good two-hand support | Extra hardware to buy and carry. Built mainly for VR/kiosks and developers, not everyday desktop shortcuts. Software generations change (Gemini, then Hyperion), and older software must be uninstalled first |
| **Google Project Gameface** (open source, Windows + Android) | Webcam, head + face expressions | Excellent accessibility design: an adjustable "gesture size" threshold, cursor smoothing, any expression can be bound to a mouse or key action | Face only (about 6 expressions), so the vocabulary is small. Aimed at gaming and accessibility. Still described as in development |
| **UCL MotionInput v3** | Webcam: hands, head, eyes, voice | Very broad: many modes, multi-finger gestures, Windows 11 swipes | Heavy and complex to configure. Non-commercial licence. Known trouble when more than one webcam is connected |
| **Camera Mouse / Enable Viacam** | Webcam, head/feature tracking | Proven, free, dwell-to-click for users who can't use their hands | Only one tracked point, so there is no gesture vocabulary at all. Dated UI |
| **HandX, GiMeSpace Cam Control** (consumer Windows apps) | Webcam, hand | Simple setup: move, click, scroll, volume | Fixed gestures and fixed actions. No per-app behaviour, and you can't teach new gestures |
| **Open-source "virtual mouse" scripts** (hamoco and many GitHub projects; OpenCV + MediaPipe + PyAutoGUI) | Webcam, hand | Free and hackable; they show MediaPipe hand tracking is good enough on a normal webcam | Gestures hard-coded in Python, jittery cursor, clicking moves the pointer, no settings UI, no way to turn it off safely |
| **Reference UX: Vision Pro / Quest pinch, Pixel "Motion Sense" (discontinued)** | Dedicated sensors | Pinch-to-select is now the most widely understood hand gesture. Motion Sense showed that a few reliable gestures beat many unreliable ones | Not available on a laptop webcam |

The underlying research point still holds: webcam pointer control is much less precise than a real mouse (one study reported about 59% vs 99% accuracy). So a good webcam tool should **not** try to replace the mouse for precise work. It should make shortcuts, media, scrolling, navigation and "from the couch" control fast and reliable.

## 2. Problems that keep coming up

1. **You can't add your own gestures.** Almost every hand-based tool ships a fixed list. Gameface lets you rebind actions, but not invent new poses.
2. **Actions are mouse-only or fixed.** Few tools let a gesture fire any hotkey, type text, launch an app, or behave differently in different apps.
3. **False triggers (the "Midas touch" problem).** Your hand moves naturally while you talk, type or reach for coffee, and commands fire by accident. Most tools have no hold times, no stability check and no quick way to lock.
4. **The cursor jumps when you click.** Scripts follow the index fingertip, and pinching to click moves that fingertip, so the click lands in the wrong place.
5. **Jitter versus lag.** Simple averaging either shakes or feels laggy. Few tools use an adaptive filter.
6. **Arm fatigue.** Mapping the whole camera view to the whole screen forces big arm movements.
7. **Little feedback.** You often can't tell what the system thinks your hand is doing, or why something did or didn't fire.
8. **Resource use and privacy.** Some apps run the camera at full rate all the time, and closed apps don't say where video goes.

## 3. What DotGesture does differently

| Problem | DotGesture's answer |
|---|---|
| Fixed gestures | **Teach-by-example custom poses.** Hold your hand in any shape for 3 seconds and it becomes a named gesture (nearest-neighbour matching on normalized hand landmarks). This works alongside 16 built-in poses and 4 swipes |
| Fixed actions | **Any gesture to any action:** hotkey or key combo, media/volume keys, hold-a-key, mouse click/double/drag, scroll mode, type text (Unicode), launch an app/file/URL, pause/resume |
| Same behaviour everywhere | **Per-app profiles** that switch automatically with the foreground app (e.g. swipes change tabs in Chrome but change slides in PowerPoint). App profiles only override the gestures they define and inherit the rest |
| False triggers | A gesture must be **stable for several frames** before it counts. Each mapping chooses a trigger: **tap**, **hold** (fires only after N ms), or **repeat** (keeps firing while held). Cooldowns on swipes. A **pause gesture** (hold the "call me" hand) locks everything except unpause |
| Click moves the cursor | The cursor follows a **palm/knuckle anchor**, not the fingertip, and briefly **freezes when a pinch begins**, so clicks land where you aimed |
| Jitter vs lag | **One Euro filter**: heavy smoothing when the hand is slow (precision), light smoothing when it's fast (responsiveness). Both are adjustable |
| Arm fatigue | Only a **small active box** in the camera view maps to the whole screen, so small wrist movements cover the screen. The box is adjustable |
| No feedback | Live preview with the skeleton, the active box, the current gesture, the active profile, and an **activity log** of every action that fired |
| Resources / privacy | Runs **100% locally**. No video is stored or sent. The camera runs at 640×480, drops to a low frame rate when no hand is seen, and the preview can be turned off |

### Default gesture set (all editable)

| Gesture | Default action |
|---|---|
| Point (index up) or L-shape | Move the cursor |
| Pinch thumb + index | Left click; hold to drag |
| Pinch thumb + middle | Right click |
| Peace (two fingers) | Scroll mode: move your hand up/down to scroll |
| Thumbs up / down | Volume up / down (repeats while held) |
| Fist (hold) | Play/pause media |
| Swipe left / right (open palm) | Back / forward (tabs in Chrome, slides in PowerPoint) |
| Swipe up / down (open palm) | Task view / show desktop |
| Rock (hold) | Screenshot tool |
| Call-me / shaka (hold 1 s) | Pause / resume DotGesture |

## Sources

- [Ultraleap Leap Motion Controller 2 downloads](https://www.ultraleap.com/downloads/leap-motion-controller-2), [Ultraleap Gemini on Steam](https://store.steampowered.com/app/2627140/Ultraleap_Gemini), [Road to VR on Gemini](https://roadtovr.com/?p=170731)
- [Google: Introducing Project Gameface](https://blog.google/technology/ai/google-project-gameface/), [Google Developers: Project Gameface](https://developers.googleblog.com/en/project-gameface-makes-gaming-accessible-to-everyone/), [Gameface on Android](https://developers.googleblog.com/en/project-gameface-launches-on-android/?linkId=9844346), [Tom's Guide on Gameface](https://www.tomsguide.com/phones/motorola-phones/googles-project-gameface-lets-you-control-games-with-your-face-heres-how)
- [UCL MotionInput v3](https://xip.cs.ucl.ac.uk/product/UCL-MotionInput-3-noncommercial-use), [MotionInput FAQ](https://students.cs.ucl.ac.uk/software/MotionInput/v2/MotionInput3-FAQ-HelpGuide.txt)
- [GiMeSpace Cam Control](https://www.softpedia.com/get/Internet/WebCam/GiMeSpace-Cam-Control.shtml), [HandX on Microsoft Store](https://apps.microsoft.com/detail/9n3ndzlnrmkz), [hamoco on PyPI](https://pypi.org/project/hamoco/1.0.0/), [GestureOS](https://futurifind.itch.io/gestureos)
- [Virtual Mouse Operation Using Webcam (2025 paper)](https://scitepress.org/publishedPapers/2025/139155/pdf/index.html)
