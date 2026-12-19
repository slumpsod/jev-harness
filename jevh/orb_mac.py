"""The floating orb on macOS: the same orb, bar and speech bubbles as jevh/orb.py (Windows), with the same `Orb` interface.

What is shared: the pictures (jevh/orb_art.py, jevh/orb_chat_art.py) and what the chat says and does (jevh/orb_chat.py).
What is the Mac's own:
- Three borderless NSPanels that never activate the app. The bar can be the key window without its app being the active one,
  so the app you were in stays in front, and gets the keyboard back by itself when the bar goes.
- Everything runs on the main thread (AppKit's rule), on the run loop pywebview starts; other threads' calls are queued to it.
- The frosted glass is the system's own live blur (NSVisualEffectView, cut to the shape), so the screen is never read and no
  Screen Recording permission is needed. How much of it shows is the same "Chat glass" setting.
- The hotkey is a Carbon hot key (RegisterEventHotKey): it needs no permission either (an event tap would need Accessibility).
- Text comes in through NSTextInputClient, so dead keys and input methods (Japanese, Chinese...) work.

Coordinates: as in jevh/orb.py, pixels from the top left of the main screen, y down. `scale` is pixels a point (2 on a Retina
screen); _Layer turns them into AppKit's points from the bottom left.
"""
from __future__ import annotations

import ctypes
import queue
import threading
import time
from typing import Callable

import AppKit
import Foundation
import objc
import Quartz
from PyObjCTools import AppHelper

from . import hotkey as hotkeys
from . import orb_art, orb_chat_art
from .orb_art import on_screen, settle
from .orb_chat import (BACKSPACE, CTRL_A, CTRL_BACKSPACE, ENTER, ESC, VK_DELETE, VK_DOWN, VK_END, VK_HOME, VK_LEFT, VK_RIGHT,
                       VK_UP, ChatState)

TICK = 0.033
FADE_STEP = 64       # alpha (of 255) per tick: about 130 ms in or out
DRAG_PIXELS = 4      # moved less than this (at 100%) between press and release: a click
RADIUS = 34          # of the water, at 100% scaling
BAR_W = 420          # the bar's width once out, at 100% scaling
GAP = 4              # between the water and the bar
HIT_ALPHA = 24       # a pixel fainter than this (the outer glow, a shadow) lets the click through to what is behind it

# what the keyboard's commands are to jevh/orb_chat.py: ("char", code) or ("key", virtual key, ctrl)
COMMANDS = {
    "insertNewline:": ("char", ENTER), "insertNewlineIgnoringFieldEditor:": ("char", ENTER), "insertLineBreak:": ("char", ENTER),
    "cancelOperation:": ("char", ESC), "deleteBackward:": ("char", BACKSPACE), "deleteWordBackward:": ("char", CTRL_BACKSPACE),
    "selectAll:": ("char", CTRL_A), "deleteForward:": ("key", VK_DELETE, False),
    "moveLeft:": ("key", VK_LEFT, False), "moveRight:": ("key", VK_RIGHT, False),
    "moveBackward:": ("key", VK_LEFT, False), "moveForward:": ("key", VK_RIGHT, False),
    "moveWordLeft:": ("key", VK_LEFT, True), "moveWordRight:": ("key", VK_RIGHT, True),
    "moveToLeftEndOfLine:": ("key", VK_HOME, False), "moveToBeginningOfLine:": ("key", VK_HOME, False),
    "moveToBeginningOfParagraph:": ("key", VK_HOME, False), "moveToBeginningOfDocument:": ("key", VK_HOME, False),
    "scrollToBeginningOfDocument:": ("key", VK_HOME, False), "moveToRightEndOfLine:": ("key", VK_END, False),
    "moveToEndOfLine:": ("key", VK_END, False), "moveToEndOfParagraph:": ("key", VK_END, False),
    "moveToEndOfDocument:": ("key", VK_END, False), "scrollToEndOfDocument:": ("key", VK_END, False),
    "moveUp:": ("key", VK_UP, False), "moveDown:": ("key", VK_DOWN, False),
}


# ---------------------------------------------------------------------- the screens
def pixel_scale() -> float:
    """Pixels a point: the sharpest screen's."""
    return max([float(s.backingScaleFactor()) for s in AppKit.NSScreen.screens() or []] + [1.0])


def _main_height() -> float:
    """The main screen's height in points: AppKit counts up from its bottom, the orb down from its top."""
    screens = AppKit.NSScreen.screens()
    return float(screens[0].frame().size.height) if screens else 0.0


def _area(rect, scale: float, height: float) -> tuple[int, int, int, int]:
    """An AppKit rectangle as (left, top, right, bottom), pixels from the main screen's top left."""
    x, y, w, h = rect.origin.x, rect.origin.y, rect.size.width, rect.size.height
    return (round(x * scale), round((height - y - h) * scale), round((x + w) * scale), round((height - y) * scale))


def monitor_areas(scale: float | None = None) -> list[tuple[int, int, int, int]]:
    """The work area (screen minus the menu bar and the Dock) of every screen attached now."""
    s, h = scale or pixel_scale(), _main_height()
    return [_area(m.visibleFrame(), s, h) for m in AppKit.NSScreen.screens() or []]


def work_area(x: int, y: int, scale: float | None = None) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the work area of the screen at (x, y), else of the nearest one."""
    areas = monitor_areas(scale)
    if not areas:
        return (0, 0, 1440, 900)

    def gap(a):
        return max(a[0] - x, 0, x - a[2]) ** 2 + max(a[1] - y, 0, y - a[3]) ** 2
    return min(areas, key=gap)


def mac_theme() -> str:
    """"light" or "dark": macOS' appearance (System Settings > Appearance)."""
    app = AppKit.NSApplication.sharedApplication()
    best = app.effectiveAppearance().bestMatchFromAppearancesWithNames_(
        [AppKit.NSAppearanceNameAqua, AppKit.NSAppearanceNameDarkAqua])
    return "dark" if best == AppKit.NSAppearanceNameDarkAqua else "light"


def cg_image(bgra: bytes, w: int, h: int):
    """Premultiplied BGRA bytes (what orb_art and orb_chat_art draw) as a CGImage."""
    provider = Quartz.CGDataProviderCreateWithCFData(Foundation.NSData.dataWithBytes_length_(bgra, len(bgra)))
    return Quartz.CGImageCreate(w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB),
                                Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little, provider, None,
                                False, Quartz.kCGRenderingIntentDefault)


def on_main(fn: Callable, *args) -> None:
    """Run fn(*args) on the main thread: now when this is it, else soon."""
    if Foundation.NSThread.isMainThread():
        fn(*args)
    else:
        AppHelper.callAfter(fn, *args)


# ---------------------------------------------------------------------- the global hotkey
class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class HotKey:
    """One system-wide hot key (Carbon), calling `fire` on the main thread. Main thread only."""

    _HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    IN_USE = -9878       # eventHotKeyExistsErr

    def __init__(self, fire: Callable[[], None]):
        self.fire = fire
        self._ref = ctypes.c_void_p()
        c = self._carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        c.GetApplicationEventTarget.restype = ctypes.c_void_p
        c.InstallEventHandler.argtypes = [ctypes.c_void_p, self._HANDLER, ctypes.c_ulong, ctypes.POINTER(_EventTypeSpec),
                                          ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID, ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.POINTER(ctypes.c_void_p)]
        c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        c.RemoveEventHandler.argtypes = [ctypes.c_void_p]
        self._proc = self._HANDLER(self._pressed)   # (kept: a freed callback would crash the process)
        self._installed = ctypes.c_void_p()
        c.InstallEventHandler(c.GetApplicationEventTarget(), self._proc, 1,
                              ctypes.byref(_EventTypeSpec(0x6B657962, 5)),   # 'keyb', kEventHotKeyPressed
                              None, ctypes.byref(self._installed))

    def _pressed(self, _next, _event, _data) -> int:
        try:
            self.fire()
        except Exception:  # noqa: BLE001 - never let an exception out into Carbon
            pass
        return 0

    def register(self, code: int, mods: int) -> int:
        """-> 0, or Carbon's error."""
        self.unregister()
        return int(self._carbon.RegisterEventHotKey(code, mods, _EventHotKeyID(0x4A455648, 1),   # 'JEVH'
                                                    self._carbon.GetApplicationEventTarget(), 0, ctypes.byref(self._ref)))

    def unregister(self) -> None:
        if self._ref:
            self._carbon.UnregisterEventHotKey(self._ref)
            self._ref = ctypes.c_void_p()

    def close(self) -> None:
        self.unregister()
        if self._installed:
            self._carbon.RemoveEventHandler(self._installed)
            self._installed = ctypes.c_void_p()

    def system_uses(self, code: int, mods: int) -> bool:
        """Is this one of macOS' own shortcuts (Spotlight, screenshots, input sources...), turned on now? Carbon registers such a
        key without an error, and it then never arrives."""
        try:
            self._carbon.CopySymbolicHotKeys.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
            arr = ctypes.c_void_p()
            if self._carbon.CopySymbolicHotKeys(ctypes.byref(arr)) != 0 or not arr:
                return False
            keys = objc.objc_object(c_void_p=arr)
            want = 0x1B00   # (the four modifiers, without caps lock and the keypad's bit)
            return any(k.get("kHISymbolicHotKeyEnabled") and int(k.get("kHISymbolicHotKeyCode", -1)) == code
                       and int(k.get("kHISymbolicHotKeyModifiers", 0)) & want == mods for k in keys)
        except Exception:  # noqa: BLE001 - only a better message depends on it
            return False


# ---------------------------------------------------------------------- the windows
class JevhOrbPanel(AppKit.NSPanel):
    """A borderless panel that is never the main window, and is the key window only when told it may be (the bar)."""

    takes_keys = False

    def canBecomeKeyWindow(self):
        return bool(self.takes_keys)

    def canBecomeMainWindow(self):
        return False


class JevhOrbView(AppKit.NSView, protocols=[objc.protocolNamed("NSTextInputClient")]):
    """Shows one picture and hands the mouse and the keyboard to the Orb (`orb`), as its part `kind`: orb, bar or bubble."""

    orb = None
    kind = ""

    def acceptsFirstMouse_(self, event):
        return True

    def acceptsFirstResponder(self):
        return self.kind == "bar"

    def mouseDownCanMoveWindow(self):
        return False

    def resetCursorRects(self):
        if self.kind == "orb":
            self.addCursorRect_cursor_(self.bounds(), AppKit.NSCursor.pointingHandCursor())

    @objc.python_method
    def _at(self, event) -> tuple[float, float]:
        """Where the mouse is in the picture, in its pixels, y down."""
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        s = self.orb.scale
        return p.x * s, (self.bounds().size.height - p.y) * s

    def mouseDown_(self, event):
        self.orb._safely(self.orb._mouse_down, self.kind)

    def mouseDragged_(self, event):
        self.orb._safely(self.orb._mouse_dragged, self.kind)

    def mouseUp_(self, event):
        self.orb._safely(self.orb._mouse_up, self.kind, *self._at(event))

    def scrollWheel_(self, event):
        dy = event.scrollingDeltaY()
        pixels = dy * self.orb.scale if event.hasPreciseScrollingDeltas() else dy * 48 * self.orb.scale
        self.orb._safely(self.orb._wheel, pixels)

    # -- the keyboard (the bar)
    def keyDown_(self, event):
        if self.kind == "bar":
            self.interpretKeyEvents_([event])

    def performKeyEquivalent_(self, event):
        """Cmd+V, Cmd+A, Cmd+C, Cmd+X: the panel's app is usually not the active one, so its Edit menu does not see them."""
        flags = event.modifierFlags() & AppKit.NSEventModifierFlagDeviceIndependentFlagsMask
        if self.kind != "bar" or flags & ~AppKit.NSEventModifierFlagCapsLock != AppKit.NSEventModifierFlagCommand:
            return False
        key = (event.charactersIgnoringModifiers() or "").lower()
        if key not in ("v", "a", "c", "x"):
            return False
        self.orb._safely(self.orb._shortcut, key)
        return True

    def doCommandBySelector_(self, selector):
        name = selector.decode() if isinstance(selector, bytes) else str(selector)
        self.orb._safely(self.orb._command, name)

    # -- NSTextInputClient
    def insertText_replacementRange_(self, text, rng):
        self.orb._safely(self.orb._typed, str(text.string() if hasattr(text, "string") else text))

    def insertText_(self, text):
        self.insertText_replacementRange_(text, Foundation.NSMakeRange(Foundation.NSNotFound, 0))

    def setMarkedText_selectedRange_replacementRange_(self, text, sel, rng):
        self.orb._safely(self.orb._composing, str(text.string() if hasattr(text, "string") else text))

    def unmarkText(self):
        self.orb._safely(self.orb._composing, "")

    def hasMarkedText(self):
        return bool(self.orb and self.orb._marked)

    def markedRange(self):
        n = len(self.orb._marked) if self.orb else 0
        return Foundation.NSMakeRange(self.orb.chat.caret, n) if n else Foundation.NSMakeRange(Foundation.NSNotFound, 0)

    def selectedRange(self):
        return Foundation.NSMakeRange(self.orb.chat.caret if self.orb else 0, 0)

    def validAttributesForMarkedText(self):
        return []

    def attributedSubstringForProposedRange_actualRange_(self, rng, actual):
        return (None, rng)

    def characterIndexForPoint_(self, point):
        return 0

    def firstRectForCharacterRange_actualRange_(self, rng, actual):
        """Where an input method puts its list of candidates: under the bar."""
        return (self.window().frame(), rng)


class JevhOrbBarDelegate(AppKit.NSObject):
    orb = None

    def windowDidResignKey_(self, note):
        if self.orb is not None:
            self.orb._safely(self.orb._bar_lost_keys)


class _Layer:
    """One panel: a picture with per-pixel alpha at a place on the screen, over the system's blur if it has a glass shape."""

    def __init__(self, orb: "Orb", kind: str):
        self.orb, self.kind = orb, kind
        self.size, self.pos = (1, 1), (0, 0)
        self.visible = False
        self.alpha = self.target = 255
        self._bytes = b""          # the picture shown, for what is under the mouse
        self._drawn = False
        self._mask = None
        p = self.panel = JevhOrbPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            Foundation.NSMakeRect(0, 0, 1, 1), AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
            AppKit.NSBackingStoreBuffered, False)
        p.takes_keys = kind == "bar"
        p.setTitle_({"orb": "Paragon orb", "bar": "Paragon chat bar", "bubble": "Paragon chat"}[kind])
        p.setReleasedWhenClosed_(False)
        p.setOpaque_(False)
        p.setBackgroundColor_(AppKit.NSColor.clearColor())
        p.setHasShadow_(False)           # (the pictures have their own)
        p.setHidesOnDeactivate_(False)
        p.setCanHide_(False)             # (Cmd+H hides the app's window; the orb is what is left of it)
        p.setBecomesKeyOnlyIfNeeded_(False)
        p.setLevel_(AppKit.NSStatusWindowLevel)
        p.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                                 | AppKit.NSWindowCollectionBehaviorStationary
                                 | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
        p.setAnimationBehavior_(AppKit.NSWindowAnimationBehaviorNone)
        root = AppKit.NSView.alloc().initWithFrame_(Foundation.NSMakeRect(0, 0, 1, 1))
        fill = AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable
        self.blur = None
        if kind != "orb":
            b = self.blur = AppKit.NSVisualEffectView.alloc().initWithFrame_(root.bounds())
            b.setBlendingMode_(AppKit.NSVisualEffectBlendingModeBehindWindow)
            b.setState_(AppKit.NSVisualEffectStateActive)
            b.setMaterial_(AppKit.NSVisualEffectMaterialHUDWindow)
            b.setAutoresizingMask_(fill)
            b.setHidden_(True)
            root.addSubview_(b)
        v = self.view = JevhOrbView.alloc().initWithFrame_(root.bounds())
        v.orb, v.kind = orb, kind
        self.image = Quartz.CALayer.layer()
        self.image.setContentsGravity_("resize")
        self.image.setActions_({"contents": None, "bounds": None, "position": None, "contentsScale": None})   # (no cross-fades)
        v.setLayer_(self.image)          # (its own layer, set first: AppKit leaves the contents alone)
        v.setWantsLayer_(True)
        v.setAutoresizingMask_(fill)
        root.addSubview_(v)
        p.setContentView_(root)
        if kind == "bar":
            p.setInitialFirstResponder_(v)

    def _frame(self):
        s, (x, y), (w, h) = self.orb.scale, self.pos, self.size
        return Foundation.NSMakeRect(x / s, _main_height() - (y + h) / s, w / s, h / s)

    def put(self, image, data: bytes, w: int, h: int, x: int, y: int, shape=None) -> None:
        """Show `image` (a CGImage; `data`: its pixels) at (x, y). `shape`: the glass's outline (an L picture), blurred behind."""
        moved = (w, h) != self.size or (x, y) != self.pos or not self._drawn
        self.size, self.pos, self._bytes, self._drawn = (w, h), (x, y), data, True
        if moved:
            self.panel.setFrame_display_(self._frame(), False)
        self.image.setContentsScale_(self.orb.scale)
        self.image.setContents_(image)
        if self.blur is not None:
            self._glass(shape)

    def _glass(self, shape) -> None:
        if shape is None:
            self.blur.setHidden_(True)
            self._mask = None
            return
        raw = shape.tobytes()
        if raw == self._mask:
            return   # (the caret blinked: the outline is the same)
        self._mask = raw
        w, h = shape.size
        # (a mask image is read by its alpha: white, premultiplied, so every channel is the outline's own value)
        four = bytearray(len(raw) * 4)
        for i in range(4):
            four[i::4] = raw
        mask = AppKit.NSImage.alloc().initWithCGImage_size_(
            cg_image(bytes(four), w, h), Foundation.NSMakeSize(w / self.orb.scale, h / self.orb.scale))
        self.blur.setMaskImage_(mask)
        self.blur.setAppearance_(AppKit.NSAppearance.appearanceNamed_(
            AppKit.NSAppearanceNameDarkAqua if self.orb.theme == "dark" else AppKit.NSAppearanceNameAqua))
        self.blur.setHidden_(False)

    def move(self, x: int, y: int) -> None:
        self.pos = (x, y)
        self.panel.setFrameOrigin_(self._frame().origin)

    def hit(self, x: float, y: float) -> bool:
        """Is there something to click at (x, y) on the screen? (The glow's edge and the shadows let clicks through.)"""
        px, py = int(x - self.pos[0]), int(y - self.pos[1])
        w, h = self.size
        i = (py * w + px) * 4 + 3
        return 0 <= px < w and 0 <= py < h and i < len(self._bytes) and self._bytes[i] >= HIT_ALPHA

    def _opacity(self) -> None:
        self.panel.setAlphaValue_(max(0, min(255, self.alpha)) / 255)

    def show(self, keys: bool = False, fade: bool = False) -> None:
        self.target = 255
        if not self.visible:
            self.visible = True
            self.alpha = 0 if fade else 255
            self._opacity()
            self.panel.orderFrontRegardless()
        if keys:
            self.panel.makeKeyAndOrderFront_(None)
            self.panel.makeFirstResponder_(self.view)

    def hide(self, fade: bool = False) -> None:
        if fade and self.visible:
            self.target = 0   # (step() hides it once it has faded out)
            return
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)
        self.alpha = self.target = 255

    @property
    def fading_out(self) -> bool:
        return self.visible and self.target == 0

    def step(self) -> bool:
        """One tick of a fade. -> True while it is fading."""
        if not self.visible or self.alpha == self.target:
            return False
        if self.target > self.alpha:
            self.alpha = min(self.target, self.alpha + FADE_STEP)
        else:
            self.alpha = max(self.target, self.alpha - FADE_STEP)
        if self.alpha <= 0 and self.target == 0:
            self.hide()
            return False
        self._opacity()
        return True

    def close(self) -> None:
        self.visible = False
        self.view.orb = None
        self.panel.orderOut_(None)
        self.panel.close()


# ---------------------------------------------------------------------- the orb
class Orb:
    """The orb and its chat: jevh/orb.py's Orb, argument for argument."""

    def __init__(self, on_click: Callable[[], None] | None = None, on_moved: Callable[[int, int], None] | None = None,
                 pos: tuple[int, int] | None = None, on_send=None, on_answer=None, on_open_app=None, on_seen=None,
                 chat: bool = True, hotkey: str | None = None, on_hotkey_away=None):
        self.on_click, self.on_moved, self.pos = on_click or (lambda: None), on_moved or (lambda x, y: None), pos
        self.on_send, self.on_answer = on_send or (lambda t: None), on_answer or (lambda q, t: None)
        self.on_open_app, self.on_seen = on_open_app or (lambda: None), on_seen or (lambda i: None)
        self.on_hotkey_away = on_hotkey_away or (lambda: False)
        self.chat_on = chat
        self.mood = "idle"
        self.visible = False
        self.chat = ChatState()
        self.bar_open = False
        self.size = (0, 0)
        self.scale = 1.0
        self.theme = "dark"
        self.glass = orb_chat_art.GLASS
        self.error = ""            # the last exception caught on the main thread (it must not reach AppKit)
        self._orb = self._bar = self._bubble = None
        self._delegate = None
        self._timer = None
        self._q: queue.Queue = queue.Queue()
        self._frames: dict[str, list] = {}     # mood -> [(CGImage or None until first shown, bytes)]
        self._i = 0
        self._ready = threading.Event()
        self._drag = None
        self._target = None
        self._bar_w = 0.0
        self._scroll = 0
        self._regions: dict = {}
        self._overflow = 0
        self._marked = ""          # what an input method is composing, not yet part of the text
        self._hotkey_wanted = hotkeys.DEFAULT if hotkey is None else hotkey
        self._hotkey = None
        self._hk = {"hotkey": "", "ok": False, "error": "not registered yet"}
        self._keys: HotKey | None = None
        self._summoned = False
        self._copied_at = 0.0
        self._told_seen = None
        self._closed = False

    # -- from any thread
    def start(self) -> None:
        on_main(self._safely, self._setup)
        if not Foundation.NSThread.isMainThread():
            self._ready.wait(10)

    def _post(self, *cmd) -> None:
        self._q.put(cmd)
        AppHelper.callAfter(self._safely, self._commands)

    def show(self) -> None:
        self._post("show")

    def hide(self) -> None:
        self._post("hide")

    def set_mood(self, mood: str) -> None:
        if mood in orb_art.MOODS and mood != self.mood:
            self._post("mood", mood)

    def chat_state(self, state: dict) -> None:
        """The conversation changed (the app's hidden chat page reports it)."""
        self._post("state", state)

    def chat_delivered(self, result: dict) -> None:
        """What the hub did with the message just sent (jevh/orb_chat.py ChatState.delivered)."""
        self._post("delivered", result)

    def toggle_chat(self) -> None:
        """What the hotkey does, from any thread."""
        self._post("toggle")

    def hotkey_status(self) -> dict:
        """{hotkey, ok, error}: whether the chat hotkey is registered on this computer."""
        return dict(self._hk)

    def close(self) -> None:
        self._post("close")

    def rect(self) -> tuple[int, int, int, int]:
        """(x, y, w, h) of the orb's window, in pixels."""
        x, y = self._orb.pos if self._orb else (0, 0)
        return x, y, *self.size

    # -- the main thread from here on
    def _safely(self, fn: Callable, *args) -> None:
        """An exception in an AppKit callback can end the app: it is kept in `error` instead."""
        if self._closed:
            return
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            self.error = f"{getattr(fn, '__name__', fn)}: {type(e).__name__}: {e}"

    def _setup(self) -> None:
        self.scale = pixel_scale()
        self.radius = radius = max(20, round(RADIUS * self.scale))
        self.size = w, h = orb_art.size_for(radius)
        self._frames["idle"] = [[None, b] for b in orb_art.frames(radius, "idle")]
        threading.Thread(target=self._draw_rest, args=(radius,), name="jevh-orb-art", daemon=True).start()
        self.theme = mac_theme()
        self._orb, self._bar, self._bubble = _Layer(self, "orb"), _Layer(self, "bar"), _Layer(self, "bubble")
        self._delegate = JevhOrbBarDelegate.alloc().init()
        self._delegate.orb = self
        self._bar.panel.setDelegate_(self._delegate)
        if self.pos:   # (back on a screen if the one it was saved on has gone)
            x, y = on_screen(int(self.pos[0]), int(self.pos[1]), w, h, monitor_areas(self.scale))
        else:          # bottom right of the main screen
            left, top, right, bottom = area = (monitor_areas(self.scale) or [(0, 0, 1440, 900)])[0]
            x, y = settle(right, bottom - h - round(40 * self.scale), w, h, area)
        self._orb.pos = (x, y)
        self._paint()
        self._keys = HotKey(lambda: self._safely(self._toggle))
        self._register_hotkey(self._hotkey_wanted)
        self._ready.set()

    def _draw_rest(self, radius: int) -> None:
        for mood in orb_art.MOODS:
            if mood not in self._frames:
                self._frames[mood] = [[None, b] for b in orb_art.frames(radius, mood)]

    def _run_timer(self) -> None:
        """Ticks only while something is on the screen: a hidden orb costs nothing."""
        want = any(layer.visible for layer in (self._orb, self._bar, self._bubble))
        if want and self._timer is None:
            self._timer = Foundation.NSTimer.timerWithTimeInterval_repeats_block_(TICK, True, lambda t: self._safely(self._tick))
            self._timer.setTolerance_(TICK / 4)
            # (the common modes: it also runs while a menu is open or a window is dragged)
            Foundation.NSRunLoop.mainRunLoop().addTimer_forMode_(self._timer, Foundation.NSRunLoopCommonModes)
        elif not want and self._timer is not None:
            self._timer.invalidate()
            self._timer = None

    def _paint(self) -> None:
        frames = self._frames.get(self.mood) or self._frames["idle"]
        f = frames[self._i % len(frames)]
        w, h = self.size
        if f[0] is None:
            f[0] = cg_image(f[1], w, h)
        self._orb.put(f[0], f[1], w, h, *self._orb.pos)

    def _put(self, layer: _Layer, img, x: int, y: int) -> None:
        data = orb_chat_art.premultiplied(img)
        shape = img.info.get("shape") if self.glass > 2 else None
        layer.put(cg_image(data, img.width, img.height), data, img.width, img.height, x, y, shape)

    # -- the chat
    def _water(self) -> tuple[float, float]:
        """Where the water's middle is on the screen (it rests a little below the middle of its frame)."""
        x, y = self._orb.pos
        w, h = self.size
        return x + w / 2, y + h / 2 + 0.08 * self.radius

    def _work_area(self) -> tuple[int, int, int, int]:
        cx, cy = self._water()
        return work_area(int(cx), int(cy), self.scale)

    def _side(self) -> str:
        """"right": the orb is on the right half of its screen, so the chat opens to its left."""
        left, _, right, _ = self._work_area()
        return "right" if self._water()[0] > (left + right) / 2 else "left"

    def _bar_look(self) -> dict:
        chat, caret = self.chat, self.chat.caret
        return dict(text=chat.text[:caret] + self._marked + chat.text[caret:], width=max(1, round(self._bar_w)), scale=self.scale,
                    caret=(self._i // 16) % 2 == 0, caret_at=caret + len(self._marked), secret=chat.secret,
                    placeholder="Type it (hidden)" if chat.secret else "Answer, or pick above" if chat.question
                    else "Ask anything...", busy=chat.pending is not None, glass=self.glass, theme=self.theme,
                    hint=hotkeys.mac_symbols(self._hotkey) if self._hotkey and self._hk.get("ok") and not chat.question
                    and chat.pending is None else "", tick=self._i // 3, selected=chat.all_selected)

    def _draw_bar(self) -> None:
        s = self.scale
        img, _ = orb_chat_art.draw_bar(**self._bar_look())
        cx, cy = self._water()
        m = round(10 * s)
        x = (cx - self.radius - GAP * s - img.width + m) if self._side() == "right" else (cx + self.radius + GAP * s - m)
        self._put(self._bar, img, round(x), round(cy - img.height / 2))

    def _draw_bubble(self) -> None:
        if not (self.chat.bubble and self.chat.bubble_open):
            self._bubble.hide(fade=True)
            return
        appearing = not self._bubble.visible or self._bubble.fading_out
        s, side = self.scale, self._side()
        cx, cy = self._water()
        left, top, right, bottom = self._work_area()
        b = self.chat.bubble
        if b.get("kind") in ("reply", "error", "note"):
            b["copied"] = time.time() - self._copied_at < 1.6
        since = b.get("since")
        look = dict(scroll=self._scroll, tick=self._i // 3, glass=self.glass, theme=self.theme,
                    elapsed=(time.time() - since) if since else None)
        img, regions, overflow = orb_chat_art.draw_bubble(b, s, tail=side, **look)
        above = cy - self.radius - img.height > top
        if not above:
            img, regions, overflow = orb_chat_art.draw_bubble(b, s, tail=side, below=True, **look)
        self._regions, self._overflow = regions, overflow
        # the tail's tip points at the water: just above it (or below), a little in from its middle
        tx = cx - 0.15 * self.radius if side == "right" else cx + 0.15 * self.radius
        x = tx - regions["tail_x"] - (8 if side == "right" else -8) * s
        if self.bar_open:   # with the bar out: the bubble sits over the bar, its tail toward the orb
            bx, by = self._bar.pos
            bw, bh = self._bar.size
            m = round(14 * s)
            x = (bx + bw - img.width + m) if side == "right" else bx - m
            y = (by - img.height + round(16 * s)) if above else (by + bh - round(16 * s))
        else:
            y = (cy - self.radius * 0.9 - img.height) if above else (cy + self.radius * 0.9)
        self._put(self._bubble, img, round(min(max(x, left), right - img.width)), round(y))
        self._bubble.show(fade=appearing)
        self._run_timer()
        seen = b.get("id") if b.get("kind") == "reply" else None
        if seen and (appearing or seen != self._told_seen):
            self._told_seen = seen   # (in a thread: it asks the chat page, whose answer needs this one)
            threading.Thread(target=self.on_seen, args=(seen,), name="jevh-orb-seen", daemon=True).start()

    def _open_bar(self) -> None:
        self.bar_open, self._bar_w, self._marked = True, float(round(40 * self.scale)), ""
        self._draw_bar()
        self._bar.show(keys=True, fade=True)
        if self.chat.bubble:
            self.chat.bubble_open = True
            self._draw_bubble()
        self._run_timer()

    def _close_chat(self, at_once: bool = False) -> None:
        """Tuck the chat away. at_once (Esc, the hotkey): the bar goes now, not faded, so the next key you press is already
        the window's that had the keyboard before."""
        self.bar_open, self._marked = False, ""
        self._bar.hide(fade=not at_once)
        self.chat.dismiss()
        self._bubble.hide(fade=True)
        if self._summoned:
            self._summoned = False
            try:
                away = self.on_hotkey_away()
            except Exception:  # noqa: BLE001
                away = True
            if away:   # (the app's window is up: the orb only came out for the hotkey)
                self.visible = False
                self._orb.hide()
        self._run_timer()

    def _bar_lost_keys(self) -> None:
        if self.bar_open:
            self._close_chat()   # a click anywhere else: the chat tucks itself away

    def _toggle(self) -> None:
        """The hotkey: the chat comes out (with the orb, if it was hidden) and takes the keyboard, or tucks away."""
        if self.bar_open:
            self._close_chat(at_once=True)
            return
        if not self.visible:
            self._summoned = True
            self._show_orb()
        self._open_bar()

    def _show_orb(self) -> None:
        self.visible = True
        x, y = self._orb.pos
        nx, ny = on_screen(x, y, *self.size, monitor_areas(self.scale))
        if (nx, ny) != (x, y):   # a screen was unplugged while the orb sat on it
            self._orb.move(nx, ny)
            self.on_moved(nx, ny)
        self._paint()
        self._orb.show()
        self._run_timer()

    def _register_hotkey(self, text: str) -> None:
        """Swap the global hotkey for `text` ("" none). One that can't be had is said in _hk."""
        if text == self._hotkey:
            return
        self._keys.unregister()
        self._hotkey = text
        if not text:
            self._hk = {"hotkey": "", "ok": False, "error": ""}
            return
        try:
            name, code, mods = hotkeys.mac(text)
        except hotkeys.HotkeyError as e:
            self._hk = {"hotkey": text, "ok": False, "error": str(e)}
            return
        if self._keys.system_uses(code, mods):
            self._hk = {"hotkey": name, "ok": False, "error": "macOS already uses it (System Settings > Keyboard > Keyboard "
                                                              "Shortcuts)"}
            return
        err = self._keys.register(code, mods)
        self._hk = {"hotkey": name, "ok": err == 0, "error": "" if err == 0 else "another app already uses it"
                    if err == HotKey.IN_USE else f"macOS refused it (error {err})"}

    def _copy(self, text: str) -> bool:
        if not text:
            return False
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()
        return bool(pb.setString_forType_(text, AppKit.NSPasteboardTypeString))

    def _paste(self) -> None:
        text = AppKit.NSPasteboard.generalPasteboard().stringForType_(AppKit.NSPasteboardTypeString)
        if text:
            self.chat.insert(str(text))

    def _act(self, action) -> None:
        if not action:
            return
        if action[0] == "send":
            self.chat.sent(action[1])
            self._scroll = 0
            threading.Thread(target=self.on_send, args=(action[1],), name="jevh-orb-send", daemon=True).start()
        elif action[0] == "answer":
            self.chat.answered(action[1])
            threading.Thread(target=self.on_answer, args=(action[1], action[2]), name="jevh-orb-answer", daemon=True).start()
        elif action[0] == "close":
            self._close_chat(at_once=True)
        elif action[0] == "paste":
            self._paste()
        if self.bar_open:
            self._draw_bar()
        self._draw_bubble()

    # -- the keyboard
    def _typed(self, text: str) -> None:
        self._marked = ""
        text = "".join(c for c in text if ord(c) >= 32 and not 0xF700 <= ord(c) <= 0xF8FF)   # (arrows and F keys have "text" too)
        if text and self.bar_open:
            self.chat.insert(text)
        self._draw_bar_if_open()

    def _composing(self, text: str) -> None:
        self._marked = text
        self._draw_bar_if_open()

    def _draw_bar_if_open(self) -> None:
        if self.bar_open:
            self._draw_bar()

    def _command(self, name: str) -> None:
        if not self.bar_open:
            return
        if name in ("scrollPageUp:", "scrollPageDown:", "pageUp:", "pageDown:"):
            self._scroll_by(round(200 * self.scale) * (1 if "Down" in name else -1))
            return
        if name in ("deleteToBeginningOfLine:", "deleteToBeginningOfParagraph:"):   # Cmd+Backspace
            c = self.chat
            c.text, c.caret, c.all_selected = ("" if c.all_selected else c.text[c.caret:]), 0, False
        elif name in COMMANDS:
            what = COMMANDS[name]
            if what[0] == "char":
                self._act(self.chat.char(what[1]))
            else:
                self.chat.key(what[1], ctrl=what[2])
        self._draw_bar_if_open()

    def _shortcut(self, key: str) -> None:
        """Cmd+V, Cmd+A; Cmd+C and Cmd+X take the whole text, when it is selected (never a password)."""
        if key == "v":
            self._paste()
        elif key == "a":
            self.chat.char(CTRL_A)
        elif self.chat.all_selected and not self.chat.secret and self._copy(self.chat.text) and key == "x":
            self.chat.char(BACKSPACE)
        self._draw_bar_if_open()

    # -- the mouse
    def _cursor(self) -> tuple[float, float]:
        p = AppKit.NSEvent.mouseLocation()
        return p.x * self.scale, (_main_height() - p.y) * self.scale

    def _mouse_down(self, kind: str) -> None:
        if kind == "orb":
            self._drag = [*self._cursor(), *self._orb.pos, False]
            self._target = None

    def _mouse_dragged(self, kind: str) -> None:
        d = self._drag
        if kind != "orb" or not d:
            return
        cx, cy = self._cursor()
        if not d[4] and max(abs(cx - d[0]), abs(cy - d[1])) > DRAG_PIXELS * self.scale:
            d[4] = True
            if self.bar_open or self._bubble.visible:
                self._close_chat()
        if d[4]:
            self._orb.move(round(d[2] + cx - d[0]), round(d[3] + cy - d[1]))

    def _mouse_up(self, kind: str, x: float, y: float) -> None:
        if kind == "bubble":
            self._click_bubble(x, y)
        elif kind == "bar":
            send = orb_chat_art.draw_bar(**self._bar_look())[1].get("send")
            if send and send[0] <= x <= send[2]:
                self._act(self.chat.char(ENTER))
        elif self._drag:
            dragged, self._drag = self._drag[4], None
            if dragged:
                ox, oy = self._orb.pos
                w, h = self.size
                self._target = settle(ox, oy, w, h, work_area(ox + w // 2, oy + h // 2, self.scale))
            elif not self.chat_on:
                threading.Thread(target=self.on_click, name="jevh-orb-click", daemon=True).start()
            elif self.bar_open:
                self._close_chat(at_once=True)
            else:
                self._open_bar()

    def _wheel(self, pixels: float) -> None:
        self._scroll_by(-round(pixels))

    def _scroll_by(self, pixels: int) -> None:
        if self._overflow:
            self._scroll = max(0, min(self._overflow, self._scroll + pixels))
            self._draw_bubble()

    def _click_bubble(self, x: float, y: float) -> None:
        def inside(r):
            return r and r[0] <= x <= r[2] and r[1] <= y <= r[3]
        if inside(self._regions.get("close")):
            self.chat.dismiss()
            self._bubble.hide(fade=True)
            return
        if inside(self._regions.get("copy")):
            if self._copy((self.chat.bubble or {}).get("text") or ""):
                self._copied_at = time.time()
            self._draw_bubble()
            return
        if inside(self._regions.get("open")):
            self._close_chat()
            threading.Thread(target=self.on_open_app, name="jevh-orb-open", daemon=True).start()
            return
        for k, r in self._regions.items():
            if k.startswith("option:") and inside(r) and self.chat.question:
                opts = self.chat.question.get("options") or []
                i = int(k.split(":")[1])
                if i < len(opts):
                    self._act(("answer", self.chat.question["id"], opts[i]))
                return

    # -- what the other threads asked for, and the clock
    def _commands(self) -> None:
        while self._orb is not None:
            try:
                cmd = self._q.get_nowait()
            except queue.Empty:
                return
            if cmd[0] == "show" and not self.visible:
                self._show_orb()
                if self.chat.bubble and self.chat.bubble_open:
                    self._draw_bubble()
            elif cmd[0] == "hide" and self.visible:
                self.visible = False
                self._orb.hide()
                self._close_chat()
            elif cmd[0] == "mood":
                self.mood = cmd[1]
            elif cmd[0] == "toggle":
                self._toggle()
            elif cmd[0] == "delivered":
                if self.chat.delivered(cmd[1]) and self.visible:
                    self._draw_bar_if_open()
                    self._draw_bubble()
            elif cmd[0] == "state":
                self._state(cmd[1])
            elif cmd[0] == "close":
                self._shut()
                return

    def _state(self, state: dict) -> None:
        hk = state.get("hotkey")
        if isinstance(hk, str):
            self._register_hotkey(hk)
        pop = self.chat.update(state)
        glass = state.get("glass")
        if isinstance(glass, (int, float)) and not isinstance(glass, bool):
            self.glass = min(100.0, max(0.0, float(glass)))
        if self.visible and (pop or self.bar_open or (self.chat.bubble_open and self._bubble.visible)):
            self._draw_bar_if_open()
            self._draw_bubble()

    def _shut(self) -> None:
        self._closed = True
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None
        self._keys.close()
        self._delegate.orb = None
        for layer in (self._bubble, self._bar, self._orb):
            layer.close()

    def _tick(self) -> None:
        self._commands()
        if self._closed:
            return
        self._i += 1
        if self._target:   # settling against the edge: a third of the way each tick
            x, y = self._orb.pos
            tx, ty = self._target
            nx, ny = x + (tx - x) * 0.3, y + (ty - y) * 0.3
            if abs(tx - nx) < 1.5 and abs(ty - ny) < 1.5:
                nx, ny, self._target = tx, ty, None
                self.on_moved(int(tx), int(ty))
            self._orb.move(int(round(nx)), int(round(ny)))
        if self._i % 30 == 0 and mac_theme() != self.theme:   # (light or dark changed)
            self.theme = mac_theme()
            self._bar._mask = self._bubble._mask = None
            self._draw_bar_if_open()
            if self._bubble.visible and not self._bubble.fading_out:
                self._draw_bubble()
        if self.visible:
            self._paint()
            if self.bar_open:
                full = BAR_W * self.scale
                if self._bar_w < full:   # sliding out
                    self._bar_w = min(full, self._bar_w + (full - self._bar_w) * 0.35 + 6)
                    self._draw_bar()
                    if self.chat.bubble_open:
                        self._draw_bubble()
                elif self._i % 16 == 0 or (self.chat.pending is not None and self._i % 3 == 0):
                    self._draw_bar()   # the caret blinks; the dots pulse while it works
            kind = (self.chat.bubble or {}).get("kind")
            if self._bubble.visible and not self._bubble.fading_out and (
                    (kind == "waiting" and self._i % 3 == 0)
                    or (self._copied_at and 1.6 < time.time() - self._copied_at < 1.7)):
                self._draw_bubble()
        faded = False
        for layer in (self._bar, self._bubble):
            was = layer.visible
            layer.step()
            faded |= was and not layer.visible
        if faded:
            self._run_timer()
        if not self._drag:   # only what can be seen catches the mouse
            mx, my = self._cursor()
            for layer in (self._orb, self._bar, self._bubble):
                if layer.visible:
                    layer.panel.setIgnoresMouseEvents_(layer.fading_out or not layer.hit(mx, my))
