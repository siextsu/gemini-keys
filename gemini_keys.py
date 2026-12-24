#!/usr/bin/python3
"""Remap PgUp/PgDn khusus kotak prompt Gemini di browser pada X11.

Hanya aktif bila:
  1. Window browser (Brave/Firefox/Chrome/Chromium) dengan judul mengandung
     "Gemini" sedang aktif.
  2. Fokus keyboard ada di elemen editable di dalam halaman web (bukan address
     bar), dideteksi lewat AT-SPI (pyatspi).

Saat aktif:
  PgDn -> Shift+Enter (baris baru di prompt)
  PgUp -> Up (pindah baris ke atas di prompt)

Di luar kondisi itu PgUp/PgDn dibiarkan berfungsi normal (scroll, dll).

Jalankan dengan Python sistem karena memakai paket apt python3-xlib dan
python3-pyatspi:
    /usr/bin/python3 gemini_keys.py
"""

from __future__ import annotations

import argparse
import os
import select
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Optional

try:
    import pyatspi
    from gi.repository import GLib
except Exception as exc:  # pragma: no cover - tergantung paket sistem
    print(f"ERROR: butuh python3-pyatspi dan PyGObject: {exc}", file=sys.stderr)
    sys.exit(1)

try:
    from Xlib import X, XK, display
    from Xlib.ext import xtest
except Exception as exc:  # pragma: no cover - tergantung paket sistem
    print(f"ERROR: butuh python3-xlib: {exc}", file=sys.stderr)
    sys.exit(1)


# Token class window browser yang didukung (dicek case-insensitive pada WM_CLASS).
BROWSER_CLASS_TOKENS = ("brave", "firefox", "navigator", "chromium", "chrome")
TITLE_TOKEN = "gemini"

_log_lock = threading.Lock()
_log_path: Optional[Path] = None


def set_log_file(path: Optional[str]) -> None:
    global _log_path
    if not path:
        _log_path = None
        return
    _log_path = Path(path).expanduser()
    try:
        _log_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    with _log_lock:
        if _log_path is not None:
            try:
                with _log_path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass
        try:
            sys.stderr.write(line)
            sys.stderr.flush()
        except OSError:
            pass


class SharedState:
    """State fokus prompt yang dibagi antara thread AT-SPI dan thread X11."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prompt_focused = False
        self._stop = threading.Event()
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)
        self._wake_r = wake_r
        self._wake_w = wake_w

    @property
    def wake_fd(self) -> int:
        return self._wake_r

    def wake(self) -> None:
        try:
            os.write(self._wake_w, b"x")
        except (BlockingIOError, OSError):
            pass

    def drain_wake(self) -> None:
        while True:
            try:
                if not os.read(self._wake_r, 1024):
                    break
            except (BlockingIOError, OSError):
                break

    def set_prompt_focused(self, value: bool) -> None:
        with self._lock:
            changed = value != self._prompt_focused
            self._prompt_focused = value
        if changed:
            self.wake()

    def prompt_focused(self) -> bool:
        with self._lock:
            return self._prompt_focused

    def stop(self) -> None:
        self._stop.set()
        self.wake()

    def stopped(self) -> bool:
        return self._stop.is_set()

    def close(self) -> None:
        for fd in (self._wake_r, self._wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


def _is_document_web(obj) -> bool:
    try:
        role = obj.getRole()
        doc_role = getattr(pyatspi, "ROLE_DOCUMENT_WEB", None)
        if doc_role is not None and role == doc_role:
            return True
    except Exception:
        pass
    try:
        return obj.getRoleName() == "document web"
    except Exception:
        return False


def _has_web_document_ancestor(obj, max_depth: int = 25) -> bool:
    current = obj
    for _ in range(max_depth):
        if current is None:
            return False
        if _is_document_web(current):
            return True
        try:
            current = current.parent
        except Exception:
            return False
    return False


def describe_focus(obj) -> dict:
    info = {
        "role": "?",
        "name": "",
        "editable": False,
        "in_web": False,
        "prompt": False,
    }
    try:
        info["role"] = obj.getRoleName()
        info["name"] = (obj.name or "")[:80]
        state = obj.getState()
        info["editable"] = bool(state.contains(pyatspi.STATE_EDITABLE))
        if info["editable"]:
            info["in_web"] = _has_web_document_ancestor(obj)
        info["prompt"] = bool(info["editable"] and info["in_web"])
    except Exception:
        pass
    return info


def _is_browser_app_name(name: str) -> bool:
    low = (name or "").lower()
    return any(token in low for token in BROWSER_CLASS_TOKENS)


def find_focused_in_gemini_browser(timeout: float = 1.5, debug: bool = False):
    """Cari elemen yang sedang fokus di frame browser berjudul Gemini.

    Dipakai saat startup untuk menginisialisasi state dan oleh mode --inspect.
    Dibatasi waktu dan jumlah node supaya tidak lama di halaman yang besar.
    """
    deadline = time.monotonic() + timeout
    try:
        desktop = pyatspi.Registry.getDesktop(0)
    except Exception as exc:
        if debug:
            log(f"AT-SPI: gagal mengambil desktop: {exc!r}")
        return None
    if desktop is None:
        return None

    try:
        app_count = desktop.childCount
    except Exception:
        return None

    for app_index in range(app_count):
        if time.monotonic() >= deadline:
            break
        try:
            app = desktop.getChildAtIndex(app_index)
        except Exception:
            continue
        if app is None:
            continue
        try:
            app_name = app.name or ""
        except Exception:
            continue
        if not _is_browser_app_name(app_name):
            continue
        try:
            frame_count = app.childCount
        except Exception:
            continue
        for frame_index in range(frame_count):
            if time.monotonic() >= deadline:
                break
            try:
                frame = app.getChildAtIndex(frame_index)
            except Exception:
                continue
            if frame is None:
                continue
            try:
                frame_name = frame.name or ""
            except Exception:
                continue
            if TITLE_TOKEN not in frame_name.lower():
                continue

            visited = 0
            stack = [frame]
            while stack and visited < 4000 and time.monotonic() < deadline:
                obj = stack.pop()
                visited += 1
                try:
                    state = obj.getState()
                    if state.contains(pyatspi.STATE_FOCUSED):
                        info = describe_focus(obj)
                        info["app"] = app_name
                        info["frame"] = frame_name
                        return info
                    child_count = obj.childCount
                    if child_count:
                        for child_index in range(child_count):
                            try:
                                child = obj.getChildAtIndex(child_index)
                            except Exception:
                                continue
                            if child is not None:
                                stack.append(child)
                except Exception:
                    continue
            if debug:
                log(f"AT-SPI: frame Gemini {frame_name!r} dipindai ({visited} node)")
    return None


def _accessible_key(obj):
    try:
        return (obj.get_process_id(), obj.path)
    except Exception:
        try:
            return (obj.get_process_id(), obj.id)
        except Exception:
            return None


def make_focus_callback(shared: SharedState, debug: bool):
    # Event unfocus dari elemen lama bisa datang setelah event fokus elemen baru.
    # Simpan identitas elemen yang sedang fokus agar event lama tidak menimpa state.
    current = {"key": None}

    def callback(event) -> None:
        try:
            if event.type != "object:state-changed:focused":
                return
            source = event.source
            key = _accessible_key(source)
            detail = getattr(event, "detail1", 1)
            if detail == 0:
                if current["key"] is not None and key != current["key"]:
                    if debug:
                        log("AT-SPI: abaikan unfocus dari elemen lama")
                    return
                current["key"] = None
                shared.set_prompt_focused(False)
                if debug:
                    log("AT-SPI: fokus dilepas -> prompt_focused=False")
                return
            current["key"] = key
            info = describe_focus(source)
            shared.set_prompt_focused(info["prompt"])
            if debug:
                log(
                    "AT-SPI: fokus -> role={role!r} name={name!r} "
                    "editable={editable} in_web={in_web} prompt={prompt}".format(**info)
                )
        except Exception as exc:
            if debug:
                log(f"AT-SPI: error saat memproses event: {exc!r}")

    return callback


class X11Worker(threading.Thread):
    """Thread X11: memantau window aktif dan menangani grab/injeksi tombol."""

    def __init__(self, shared: SharedState, debug: bool = False) -> None:
        super().__init__(name="gemini-keys-x11", daemon=True)
        self.shared = shared
        self.debug = debug
        self._x_errors: list = []
        self._grab_desired = False
        self._grabbed: list[tuple[int, int]] = []
        self.d = None
        self.root = None
        self.active_win = None
        self.active_win_id = 0
        self.active_class = ""
        self.active_title = ""
        self.is_gemini_window = False

    # ---- error handling ----
    def _on_x_error(self, err, request) -> None:
        self._x_errors.append(err)

    # ---- setup ----
    def _numlock_mask(self) -> int:
        try:
            keycode = self.d.keysym_to_keycode(XK.string_to_keysym("Num_Lock"))
            mapping = self.d.get_modifier_mapping()
            for index, keycodes in enumerate(mapping):
                if keycode in keycodes:
                    return 1 << index
        except Exception:
            pass
        return X.Mod2Mask

    def _setup(self) -> None:
        self.d = display.Display()
        self.d.set_error_handler(self._on_x_error)
        self.root = self.d.screen().root

        self.atom_active = self.d.intern_atom("_NET_ACTIVE_WINDOW")
        self.atom_net_wm_name = self.d.intern_atom("_NET_WM_NAME")
        self.atom_wm_name = self.d.intern_atom("WM_NAME")
        self.atom_wm_class = self.d.intern_atom("WM_CLASS")
        self.kc_pgup = self.d.keysym_to_keycode(XK.string_to_keysym("Prior"))
        self.kc_pgdn = self.d.keysym_to_keycode(XK.string_to_keysym("Next"))
        self.kc_shift = self.d.keysym_to_keycode(XK.string_to_keysym("Shift_L"))
        self.kc_return = self.d.keysym_to_keycode(XK.string_to_keysym("Return"))
        self.kc_up = self.d.keysym_to_keycode(XK.string_to_keysym("Up"))

        missing = [
            name
            for name, value in (
                ("Prior", self.kc_pgup),
                ("Next", self.kc_pgdn),
                ("Shift_L", self.kc_shift),
                ("Return", self.kc_return),
                ("Up", self.kc_up),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(f"keycode tidak ditemukan untuk: {', '.join(missing)}")

        numlock = self._numlock_mask()
        self.mod_combos = sorted({0, X.LockMask, numlock, X.LockMask | numlock})

        try:
            self.root.change_attributes(event_mask=X.PropertyChangeMask)
        except Exception:
            pass

    # ---- window aktif ----
    def _deselect_active(self) -> None:
        old = self.active_win
        self.active_win = None
        if old is not None:
            try:
                old.change_attributes(event_mask=X.NoEventMask)
            except Exception:
                pass

    def _update_active_window(self) -> None:
        wid = 0
        try:
            prop = self.root.get_full_property(self.atom_active, X.AnyPropertyType)
            if prop and len(prop.value) > 0:
                wid = int(prop.value[0])
        except Exception:
            wid = 0

        if wid == self.active_win_id:
            self._refresh_active_props()
            return

        self._deselect_active()
        self.active_win_id = wid
        if wid:
            try:
                win = self.d.create_resource_object("window", wid)
                win.change_attributes(event_mask=X.PropertyChangeMask)
                self.active_win = win
            except Exception:
                self.active_win = None
                self.active_win_id = 0
        self._refresh_active_props()

    @staticmethod
    def _decode_prop(prop) -> str:
        if not prop or prop.value in (None, b"", ""):
            return ""
        value = prop.value
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value)

    def _refresh_active_props(self) -> None:
        title = ""
        cls = ""
        win = self.active_win
        if win is not None:
            try:
                prop = win.get_full_property(self.atom_net_wm_name, X.AnyPropertyType)
                title = self._decode_prop(prop)
                if not title:
                    prop = win.get_full_property(self.atom_wm_name, X.AnyPropertyType)
                    title = self._decode_prop(prop)
            except Exception:
                title = ""
            try:
                pair = win.get_wm_class()
                if pair:
                    cls = " ".join(part for part in pair if part)
            except Exception:
                cls = ""

        matches = self._matches_gemini(cls, title)
        changed = (
            matches != self.is_gemini_window
            or title != self.active_title
            or cls != self.active_class
        )
        self.active_class = cls
        self.active_title = title
        self.is_gemini_window = matches
        if changed and self.debug:
            log(
                f"X11: window aktif class={cls!r} title={title!r} "
                f"gemini_window={matches}"
            )
        self._update_grabs()

    @staticmethod
    def _matches_gemini(cls: str, title: str) -> bool:
        if TITLE_TOKEN not in (title or "").lower():
            return False
        low_cls = (cls or "").lower()
        return any(token in low_cls for token in BROWSER_CLASS_TOKENS)

    # ---- grab / ungrab ----
    def _should_grab(self) -> bool:
        return bool(self.is_gemini_window and self.shared.prompt_focused())

    def _update_grabs(self) -> None:
        desired = self._should_grab()
        if desired == self._grab_desired:
            return
        self._grab_desired = desired
        if desired:
            self._grab_keys()
        else:
            self._ungrab_keys()
        if self.debug:
            log(f"X11: grab={'ON' if desired else 'OFF'}")

    def _grab_keys(self) -> None:
        self._grabbed.clear()
        self._x_errors.clear()
        for keycode in (self.kc_pgup, self.kc_pgdn):
            for mask in self.mod_combos:
                try:
                    self.root.grab_key(
                        keycode, mask, True, X.GrabModeAsync, X.GrabModeAsync
                    )
                    self._grabbed.append((keycode, mask))
                except Exception:
                    pass
        try:
            self.d.sync()
        except Exception:
            pass
        if self._x_errors:
            log(
                "PERINGATAN: sebagian grab PgUp/PgDn gagal "
                f"({len(self._x_errors)} error X); mungkin bentrok shortcut lain."
            )
            self._x_errors.clear()

    def _ungrab_keys(self) -> None:
        for keycode, mask in self._grabbed:
            try:
                self.root.ungrab_key(keycode, mask)
            except Exception:
                pass
        self._grabbed.clear()
        try:
            self.d.sync()
        except Exception:
            pass
        self._x_errors.clear()

    # ---- injeksi tombol ----
    def _send_tap(self, keycode: int) -> None:
        xtest.fake_input(self.d, X.KeyPress, keycode)
        xtest.fake_input(self.d, X.KeyRelease, keycode)
        self.d.sync()

    def _send_shift_return(self) -> None:
        xtest.fake_input(self.d, X.KeyPress, self.kc_shift)
        self.d.sync()
        self._send_tap(self.kc_return)
        xtest.fake_input(self.d, X.KeyRelease, self.kc_shift)
        self.d.sync()

    def _handle_keypress(self, event) -> None:
        if event.detail not in (self.kc_pgup, self.kc_pgdn):
            return
        if not self._should_grab():
            # Grab sempat aktif tapi kondisi sudah berubah: biarkan event asli lewat.
            try:
                self.d.allow_events(X.ReplayKeyboard, event.time)
                self.d.flush()
            except Exception:
                pass
            if self.debug:
                log("X11: keypress saat kondisi tidak aktif -> ReplayKeyboard")
            return

        # Lepas active grab agar XTEST dikirim ke window fokus, bukan ke daemon.
        try:
            self.d.ungrab_keyboard(X.CurrentTime)
            self.d.flush()
        except Exception:
            pass

        if event.detail == self.kc_pgdn:
            self._send_shift_return()
            if self.debug:
                log("X11: PgDn -> Shift+Return")
        else:
            self._send_tap(self.kc_up)
            if self.debug:
                log("X11: PgUp -> Up")

    # ---- loop ----
    def _handle_event(self, event) -> None:
        etype = event.type
        if etype == X.PropertyNotify:
            wid = getattr(getattr(event, "window", None), "id", 0)
            atom = getattr(event, "atom", None)
            if wid == self.root.id and atom == self.atom_active:
                self._update_active_window()
            elif wid == self.active_win_id and atom in (
                self.atom_net_wm_name,
                self.atom_wm_name,
                self.atom_wm_class,
            ):
                # WM_CLASS tidak dipantau sebagai properti di sini; refresh aman.
                self._refresh_active_props()
        elif etype == X.KeyPress:
            self._handle_keypress(event)
        elif etype == X.KeyRelease:
            pass

    def run(self) -> None:
        try:
            self._setup()
            self._update_active_window()
            self.d.flush()
        except Exception as exc:
            log(f"ERROR: gagal inisialisasi X11: {exc!r}")
            try:
                GLib.idle_add(pyatspi.Registry.stop)
            except Exception:
                pass
            return

        try:
            while not self.shared.stopped():
                # pending_events() bisa membaca event yang sudah dibuffer Xlib.
                while self.d.pending_events():
                    self._handle_event(self.d.next_event())
                self._update_grabs()
                try:
                    ready, _, _ = select.select(
                        [self.d.fileno(), self.shared.wake_fd], [], [], 0.2
                    )
                except (OSError, ValueError):
                    break
                if self.shared.wake_fd in ready:
                    self.shared.drain_wake()
        except Exception as exc:
            log(f"ERROR: X11 worker berhenti: {exc!r}")
            try:
                GLib.idle_add(pyatspi.Registry.stop)
            except Exception:
                pass
        finally:
            try:
                if self._grabbed:
                    self._ungrab_keys()
                self._deselect_active()
            except Exception:
                pass
            try:
                if self.d is not None:
                    self.d.close()
            except Exception:
                pass


def inspect_once(debug: bool = False) -> int:
    """Cetak kondisi window aktif dan elemen fokus AT-SPI saat ini."""
    try:
        d = display.Display()
        root = d.screen().root
        atom_active = d.intern_atom("_NET_ACTIVE_WINDOW")
        atom_net_wm_name = d.intern_atom("_NET_WM_NAME")
        atom_wm_name = d.intern_atom("WM_NAME")
        prop = root.get_full_property(atom_active, X.AnyPropertyType)
        wid = int(prop.value[0]) if prop and len(prop.value) > 0 else 0
        win = d.create_resource_object("window", wid) if wid else None
        title = cls = ""
        if win is not None:
            p = win.get_full_property(atom_net_wm_name, X.AnyPropertyType)
            title = X11Worker._decode_prop(p)
            if not title:
                p = win.get_full_property(atom_wm_name, X.AnyPropertyType)
                title = X11Worker._decode_prop(p)
            pair = win.get_wm_class()
            if pair:
                cls = " ".join(part for part in pair if part)
        gemini_window = X11Worker._matches_gemini(cls, title)
        print(f"Window aktif : {hex(wid) if wid else '-'}")
        print(f"Class        : {cls!r}")
        print(f"Judul        : {title!r}")
        print(f"Browser Gemini: {gemini_window}")
        info = find_focused_in_gemini_browser(timeout=2.0, debug=debug)
        if info is None:
            print("AT-SPI       : elemen fokus di frame Gemini tidak ditemukan")
            print("               (pastikan browser sudah di-restart agar aksesibilitas aktif)")
        else:
            print(
                "AT-SPI fokus : "
                f"role={info.get('role')!r} name={info.get('name')!r} "
                f"editable={info.get('editable')} in_web={info.get('in_web')}"
            )
            print(f"Prompt fokus : {info.get('prompt')}")
        try:
            d.close()
        except Exception:
            pass
    except Exception as exc:
        print(f"ERROR inspect: {exc!r}", file=sys.stderr)
        return 1
    return 0


def run_daemon(debug: bool = False) -> int:
    shared = SharedState()

    # Inisialisasi state fokus kalau daemon dijalankan saat prompt sudah fokus.
    initial = find_focused_in_gemini_browser(timeout=1.2, debug=debug)
    try:
        if not getattr(pyatspi.Registry, "has_implementations", True):
            log("ERROR: AT-SPI tidak tersedia. Pastikan at-spi2-core berjalan.")
            shared.close()
            return 1
    except Exception:
        pass
    if initial is not None:
        shared.set_prompt_focused(bool(initial.get("prompt")))
        if debug:
            log(
                "Startup fokus: role={role!r} name={name!r} editable={editable} "
                "in_web={in_web} prompt={prompt}".format(**initial)
            )

    callback = make_focus_callback(shared, debug)
    try:
        pyatspi.Registry.registerEventListener(
            callback, "object:state-changed:focused"
        )
    except Exception as exc:
        log(f"ERROR: gagal mendaftarkan listener AT-SPI: {exc!r}")
        shared.close()
        return 1

    worker = X11Worker(shared, debug=debug)
    worker.start()

    # GLib.unix_signal_add memanggil handler dengan user_data (bukan nomor sinyal).
    def handle_signal(*_args):
        log("Sinyal berhenti diterima, berhenti...")
        shared.stop()
        try:
            pyatspi.Registry.stop()
        except Exception:
            pass
        return False

    try:
        signal_sources = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            source_id = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, handle_signal)
            if source_id:
                signal_sources.append(source_id)
    except Exception:
        pass

    try:
        log(
            "gemini-keys aktif: PgDn/PgUp di-remap hanya saat fokus di kotak "
            "prompt Gemini (browser ber-aksesibilitas)."
        )
        pyatspi.Registry.start(gil=False)
    except KeyboardInterrupt:
        shared.stop()
    finally:
        shared.stop()
        worker.join(timeout=3.0)
        try:
            pyatspi.Registry.deregisterEventListener(
                callback, "object:state-changed:focused"
            )
        except Exception:
            pass
        shared.close()
        log("gemini-keys berhenti.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Remap PgUp/PgDn khusus kotak prompt Gemini di X11"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="tampilkan log detail perubahan window dan fokus AT-SPI",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="tulis log juga ke file (mis. ~/.cache/gemini-keys.log)",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="cek sekali kondisi window aktif + elemen fokus lalu keluar",
    )
    args = parser.parse_args(argv)
    set_log_file(args.log_file)

    if args.inspect:
        return inspect_once(debug=args.debug)
    return run_daemon(debug=args.debug)


if __name__ == "__main__":
    sys.exit(main())
