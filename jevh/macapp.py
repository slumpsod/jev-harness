"""The desktop app's Mac side (jevh/app.py): what jevh/winchrome.py, the Start menu entry, the Startup folder and the taskbar
are on Windows.

- `Chrome`: the window without a title bar of its own. The page fills it, the Mac's three buttons sit over the page's top left
  corner, and the page's top strip drags it (jevh/web/static/app-chrome.js calls `drag`: WKWebView has no `app-region`).
- `watch_app`: Cmd+Q, Quit in the Dock and a log-out really quit (pywebview would ask the window, whose close only hides it);
  hiding the app (Cmd+H) brings the orb out; opening the app again shows the window.
- `install_bundle`: Paragon.app in ~/Applications, so Spotlight, Launchpad and the Dock can open it.
- `login_item`: a LaunchAgent that starts it, hidden, at login ("Start at login" in the menu bar menu).

The paths and files are plain Python (tested anywhere); AppKit is imported only by what needs a screen.
"""
from __future__ import annotations

import plistlib
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable

BUNDLE_ID = "ai.paragon.app"     # (not ai.jevh.*: mac/install_autostart.sh waits for every service of that name to stop)
REGULAR, ACCESSORY = 0, 1        # NSApplicationActivationPolicy: in the Dock and Cmd+Tab, or only in the menu bar


# ---------------------------------------------------------------------- Paragon.app and the login item
def bundle_path() -> Path:
    return Path.home() / "Applications" / "Paragon.app"


def login_item() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"


def install_bundle(path: Path | None = None, python: str | None = None) -> Path:
    """Write Paragon.app: a small launcher for this checkout's Python (`paragon app`), with the orb as its icon. Run it again
    after moving the checkout."""
    app = path or bundle_path()
    if app.exists() and not _ours(app):
        raise RuntimeError(f"{app} is another app: move it away first")
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True, exist_ok=True)
    (contents / "Resources").mkdir(exist_ok=True)
    info = {"CFBundleIdentifier": BUNDLE_ID, "CFBundleName": "Paragon", "CFBundleDisplayName": "Paragon",
            "CFBundleExecutable": "paragon", "CFBundlePackageType": "APPL", "CFBundleVersion": "1",
            "CFBundleShortVersionString": "1.0", "NSHighResolutionCapable": True, "LSMinimumSystemVersion": "12.0"}
    try:
        write_icns(contents / "Resources" / "orb.icns")
        info["CFBundleIconFile"] = "orb"
    except Exception:  # noqa: BLE001 - no numpy or Pillow: the plain app icon
        pass
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    run = contents / "MacOS" / "paragon"
    run.write_text("#!/bin/bash\n# Opens Paragon (written by `paragon app install`).\ncd \"$HOME\"\n"
                   f"exec {shlex.quote(python or sys.executable)} -m jevh app \"$@\"\n", encoding="utf-8")
    run.chmod(0o755)
    if sys.platform == "darwin":   # (signed for this Mac only: a permission given to it is then remembered as this app's)
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], capture_output=True, timeout=60)
    return app


def _ours(app: Path) -> bool:
    try:
        return plistlib.loads((app / "Contents" / "Info.plist").read_bytes()).get("CFBundleIdentifier") == BUNDLE_ID
    except (OSError, ValueError):
        return False


def write_icns(path: Path) -> str:
    from . import orb_art
    orb_art.icon_image(1024).save(path, format="ICNS")
    return str(path)


def login_command() -> list[str]:
    """What runs at login: Paragon.app when it is installed (it keeps its name and its permissions), else this Python."""
    if _ours(bundle_path()):
        return ["/usr/bin/open", "-g", "-a", str(bundle_path()), "--args", "--hidden"]
    return [sys.executable, "-m", "jevh", "app", "--hidden"]


def set_login_item(on: bool) -> None:
    """Start at login, or not. Read by macOS at the next login: nothing is started or stopped now."""
    f = login_item()
    if not on:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(plistlib.dumps({"Label": BUNDLE_ID, "ProgramArguments": login_command(), "RunAtLoad": True,
                                  "ProcessType": "Interactive", "WorkingDirectory": str(Path.home()),
                                  "LimitLoadToSessionType": "Aqua"}))


# ---------------------------------------------------------------------- AppKit
def on_main(fn: Callable, *args) -> None:
    """Run fn(*args) on the main thread, where AppKit must be used: now when this is it, else soon."""
    from Foundation import NSThread
    from PyObjCTools import AppHelper
    if NSThread.isMainThread():
        fn(*args)
    else:
        AppHelper.callAfter(fn, *args)


def in_dock(on: bool) -> None:
    """With its window up the app is in the Dock and Cmd+Tab; in the menu bar only, it is not (as in the Windows tray)."""
    def switch():
        import AppKit
        app = AppKit.NSApplication.sharedApplication()
        if app.activationPolicy() != (REGULAR if on else ACCESSORY):
            app.setActivationPolicy_(REGULAR if on else ACCESSORY)
        if on:
            app.activateIgnoringOtherApps_(True)
    on_main(switch)


def window_visible(native) -> bool:
    import AppKit
    return bool(native.isVisible()) and not native.isMiniaturized() and not AppKit.NSApplication.sharedApplication().isHidden()


def watch_app(on_quit: Callable[[], None], on_show: Callable[[], None], on_hide: Callable[[], None],
              on_unhide: Callable[[], None]) -> None:
    """(before the first window is made) The app's own answers to macOS; see the top of this file. on_quit() returns once what
    must end has ended: the process goes right after it."""
    from webview.platforms import cocoa
    base = cocoa.BrowserView.AppDelegate
    cocoa.info["CFBundleName"] = "Paragon"   # (the menu bar would say Python)

    class JevhAppDelegate(base):
        def applicationShouldTerminate_(self, app):
            on_quit()
            return 1   # NSTerminateNow

        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            on_show()
            return False

        def applicationDidHide_(self, note):
            on_hide()

        def applicationDidUnhide_(self, note):
            on_unhide()

    cocoa.BrowserView.AppDelegate = JevhAppDelegate


def keep_awake_for_chat():
    """No App Nap: with its window away the app looks idle to macOS, which would then put off the chat page's updates (a reply
    would reach the orb late). The Mac itself may still sleep. -> the activity, to keep."""
    import Foundation
    options = getattr(Foundation, "NSActivityUserInitiatedAllowingIdleSystemSleep", 0x00FFFFFF & ~(1 << 20))
    return Foundation.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(options, "The orb shows the assistant's replies")


def keep_page_running(window) -> None:
    """WebKit suspends a page that is in no window on the screen (its default since macOS 14), and the orb's chat page never
    is: a reply only reached the orb once the next message woke the page. `window`: pywebview's, once it is made."""
    def switch():
        from webview.platforms import cocoa
        # (its own list: the native window only gets the web view when the first page has loaded)
        prefs = cocoa.BrowserView.instances[window.uid].webview.configuration().preferences()
        if prefs.respondsToSelector_("setInactiveSchedulingPolicy:"):
            prefs.setInactiveSchedulingPolicy_(2)   # WKInactiveSchedulingPolicyNone
    on_main(switch)


def tray_image(icon, img) -> None:
    """The menu bar picture, sharp on a Retina screen (pystray makes it at one pixel a point)."""
    import io

    import AppKit
    import Foundation
    b = io.BytesIO()
    img.resize((44, 44)).save(b, "png")
    data = b.getvalue()
    ns = AppKit.NSImage.alloc().initWithData_(Foundation.NSData.dataWithBytes_length_(data, len(data)))
    ns.setSize_(Foundation.NSMakeSize(22, 22))
    icon._status_item.button().setImage_(ns)


class Chrome:
    """The app's main window (an NSWindow) with the page up to its top edge. Same methods as winchrome.Chrome, and `drag`."""

    def __init__(self, native):
        self.win = native

    def install(self) -> None:
        """(main thread, before the window shows)"""
        import AppKit
        w = self.win
        w.setStyleMask_(w.styleMask() | AppKit.NSWindowStyleMaskFullSizeContentView)
        w.setTitlebarAppearsTransparent_(True)
        w.setTitleVisibility_(AppKit.NSWindowTitleHidden)
        w.setCollectionBehavior_(w.collectionBehavior() | AppKit.NSWindowCollectionBehaviorFullScreenPrimary)
        bar = w.contentView().superview().subviews().lastObject()
        if bar is not None and hasattr(bar, "setBackgroundColor_"):   # (pywebview paints the title bar)
            bar.setBackgroundColor_(AppKit.NSColor.clearColor())

    def minimize(self) -> None:
        on_main(self.win.miniaturize_, None)

    def toggle_maximize(self) -> None:
        on_main(self.win.performZoom_, None)

    def maximized(self) -> bool:
        return bool(self.win.isZoomed()) and not self.full_screen()

    def full_screen(self) -> bool:
        import AppKit
        return bool(self.win.styleMask() & AppKit.NSWindowStyleMaskFullScreen)

    def drag(self) -> None:
        """The page's top strip was pressed: the window follows the mouse until it is let go."""
        on_main(self._drag)

    def _drag(self) -> None:
        import AppKit
        if not AppKit.NSEvent.pressedMouseButtons() & 1 or self.full_screen():
            return   # (let go before this arrived: the window would stick to the mouse)
        where = self.win.convertPointFromScreen_(AppKit.NSEvent.mouseLocation())
        down = AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
            AppKit.NSEventTypeLeftMouseDown, where, 0, AppKit.NSProcessInfo.processInfo().systemUptime(),
            self.win.windowNumber(), None, 0, 1, 1.0)
        self.win.performWindowDragWithEvent_(down)

    def double_click(self) -> None:
        """A double-click on the strip does what System Settings says a title bar's does."""
        def act():
            import Foundation
            what = Foundation.NSUserDefaults.standardUserDefaults().stringForKey_("AppleActionOnDoubleClick") or "Maximize"
            if what == "Minimize":
                self.win.miniaturize_(None)
            elif what != "None":
                self.win.performZoom_(None)
        on_main(act)

    def background(self, color: str) -> None:
        """What shows at the edges while the window is resized: the page's own colour."""
        import AppKit
        c = color.lstrip("#")
        try:
            r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
        except ValueError:
            return
        on_main(self.win.setBackgroundColor_, AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1.0))
