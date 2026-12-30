#!/usr/bin/env python3
"""Street Fighter Alpha 3 native PC port: the converter app.

Turns your own disc image (GDI, CUE/BIN or CHD) into the native game, on your
machine: pick the image and an install folder, Convert, Play. Nothing from the
game is shipped with this app; it reads your disc and builds from it locally.
The same steps as `sfa3port.py setup` (tools/pipeline.py).
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "recomp"))

import pipeline  # noqa: E402
import self_update  # noqa: E402
import shortcuts  # noqa: E402
from version import VERSION  # noqa: E402

TITLE = "Street Fighter Alpha 3 — PC port setup"
NEEDED_GB = 4  # unpacked image + extracted disc + build work files, at most
UPDATE_GB = 1.5  # an update: extracted disc + generated C


# started by RecompLauncher (https://recomplauncher.com, recomplauncher.json): it installs and updates
# this app itself, and keeps everything the game makes in its data folder (RECOMPLAUNCHER_DATA)
UNDER_LAUNCHER = os.environ.get("RECOMPLAUNCHER") == "1"
LAUNCHER_DATA = os.environ.get("RECOMPLAUNCHER_DATA") or None


def settings_path():
    """This app's own settings (the last disc image and install folder), per user (under RecompLauncher: in
    its data folder, as everything the launcher keeps)."""
    if LAUNCHER_DATA:
        return os.path.join(LAUNCHER_DATA, "setup-settings.json")
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "SFA3-Setup", "settings.json")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "sfa3-setup", "settings.json")


def load_settings():
    try:
        with open(settings_path()) as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(**values):
    v = load_settings()
    v.update({k: x for k, x in values.items() if x is not None})
    try:
        os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
        with open(settings_path(), "w") as f:
            json.dump(v, f, indent=1)
    except OSError:
        pass  # remembering is a convenience


def same_file(a, b):
    try:
        return bool(a and b) and os.path.samefile(a, b)
    except OSError:
        return False


# ---------------- look: dark (the default) or light ----------------

PALETTES = {
    "dark": {"bg": "#1e2026", "panel": "#262931", "field": "#2e323b", "fg": "#e6e8ee", "muted": "#a4a9b6",
             "faint": "#7d8391", "border": "#3c414c", "button": "#343944", "button_hi": "#414755",
             "accent": "#4c8dff", "link": "#6ea8ff", "ok": "#5cc46a", "busy": "#f0a030", "err": "#ff6b6b",
             "trough": "#2e323b", "select": "#3d5a8a"},
    "light": {"bg": "#f2f2f2", "panel": "#f2f2f2", "field": "#ffffff", "fg": "#1e1e1e", "muted": "#555555",
              "faint": "#777777", "border": "#b8b8b8", "button": "#e4e4e4", "button_hi": "#d6d6d6",
              "accent": "#3576d0", "link": "#1a5fb4", "ok": "#2a8a2a", "busy": "#c07000", "err": "#c02020",
              "trough": "#dcdcdc", "select": "#b5cdf0"},
}


def apply_theme(root, dark, log=None):
    """Colour every widget: ttk styles (Muted / Faint / Link / Ok / Busy / Err .TLabel for coloured text),
    the window, the log, and on Windows the title bar."""
    c = PALETTES["dark" if dark else "light"]
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")  # the one theme every colour can be set in, on Windows too
    style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                    bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["trough"],
                    selectbackground=c["select"], selectforeground=c["fg"], insertcolor=c["fg"])
    style.map(".", foreground=[("disabled", c["faint"])])
    style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["muted"])
    style.configure("TButton", background=c["button"], bordercolor=c["border"], focuscolor=c["accent"],
                    lightcolor=c["button"], darkcolor=c["button"], padding=(10, 4))
    style.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["accent"]), ("active", c["button_hi"])],
              foreground=[("disabled", c["faint"])])
    style.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"])
    style.map("TEntry", bordercolor=[("focus", c["accent"])])
    style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"], indicatorbackground=c["field"],
                    indicatorforeground=c["fg"])
    style.map("TCheckbutton", background=[("active", c["bg"])], indicatorbackground=[("selected", c["accent"])])
    style.configure("Horizontal.TProgressbar", background=c["accent"], troughcolor=c["trough"],
                    bordercolor=c["border"], lightcolor=c["accent"], darkcolor=c["accent"])
    for name, key in (("Muted", "muted"), ("Faint", "faint"), ("Link", "link"), ("Ok", "ok"), ("Busy", "busy"),
                      ("Err", "err")):
        style.configure(f"{name}.TLabel", foreground=c[key])
    if not hasattr(root, "skip_font"):  # a step that won't run: struck through (the font kept alive on the window)
        from tkinter import font
        root.skip_font = font.nametofont("TkDefaultFont").copy()
        root.skip_font.configure(overstrike=1)
    style.configure("Skip.TLabel", foreground=c["faint"], font=root.skip_font)
    root.configure(background=c["bg"])
    if log is not None:
        log.configure(background=c["field"], foreground=c["fg"], insertbackground=c["fg"],
                      selectbackground=c["select"], highlightthickness=0, relief="flat")
    if os.name == "nt":  # the title bar (Windows 10 1809+ / 11; ignored elsewhere)
        try:
            import ctypes
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            on = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (and its pre-20H1 number)
                if not ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)):
                    break
        except Exception:
            pass


class Spinner:
    """A small turning arc next to the step that is running (drawn, so it looks the same everywhere)."""
    SIZE = 14

    def __init__(self, parent, dark):
        self.canvas = tk.Canvas(parent, width=self.SIZE, height=self.SIZE, highlightthickness=0, borderwidth=0)
        self.arc = self.canvas.create_arc(2, 2, self.SIZE - 2, self.SIZE - 2, start=0, extent=270, style="arc",
                                          width=2)
        self.angle, self.running = 0, False
        self.recolor(dark)

    def recolor(self, dark):
        c = PALETTES["dark" if dark else "light"]
        self.canvas.configure(background=c["bg"])
        self.canvas.itemconfigure(self.arc, outline=c["busy"])

    def show(self, row):
        self.canvas.grid(row=row, column=0, padx=(10, 4), pady=1)
        if not self.running:
            self.running = True
            self.turn()

    def hide(self):
        self.running = False
        self.canvas.grid_remove()

    def turn(self):
        if not self.running:
            return
        self.angle = (self.angle - 30) % 360
        self.canvas.itemconfigure(self.arc, start=self.angle)
        self.canvas.after(70, self.turn)


def default_install():
    if LAUNCHER_DATA:  # where --prepare builds it
        return os.path.join(LAUNCHER_DATA, "game")
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "SFA3")
    return os.path.join(os.path.expanduser("~"), "Games", "SFA3")


class App:
    def __init__(self, root, after_update=None, update_failed=False):
        self.root = root
        self.update_failed = update_failed  # started again by the update's helper, which had to undo it
        self.events = queue.Queue()
        self.worker = None
        self.game = None
        self.info = None  # the install's install.json
        root.title(f"{TITLE} {VERSION}")
        root.minsize(620, 520)
        self.dark = tk.BooleanVar(value=load_settings().get("dark", True))
        apply_theme(root, self.dark.get())
        pad = {"padx": 12, "pady": 6}

        ttk.Label(root, text="Street Fighter Alpha 3", font=("TkDefaultFont", 16, "bold")).pack(anchor="w", padx=12,
                                                                                               pady=(14, 0))
        self.subtitle = ttk.Label(root, text="Builds the native PC version from your own Dreamcast disc. Nothing from "
                                             "the game is included with this app.", wraplength=590, style="Muted.TLabel")
        self.subtitle.pack(anchor="w", **pad)

        self.update_bar = ttk.Frame(root)  # shown when a newer version of this app is out
        self.update_label = ttk.Label(self.update_bar, style="Link.TLabel", wraplength=470)
        self.update_label.pack(side="left")
        self.update_btn = ttk.Button(self.update_bar, text="Get it", command=self.get_new_app)
        self.update_btn.pack(side="left", padx=8)
        self.new_app = None
        remembered = load_settings()
        self.auto_update = tk.BooleanVar(value=bool(remembered.get("auto_update_game", False)))
        ttk.Checkbutton(self.update_bar, text="Then update the game by itself", variable=self.auto_update,
                        command=lambda: save_settings(auto_update_game=self.auto_update.get())).pack(side="left")

        form = ttk.Frame(root)
        form.pack(fill="x", **pad)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Disc image").grid(row=0, column=0, sticky="w")
        last_image = remembered.get("image", "")
        self.image = tk.StringVar(value=last_image if os.path.isfile(last_image) else "")
        ttk.Entry(form, textvariable=self.image).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(form, text="Browse…", command=self.pick_image).grid(row=0, column=2)
        ttk.Label(form, text="GDI, CUE/BIN (Redump) or CHD of Street Fighter Alpha 3 (USA)", style="Faint.TLabel").grid(
            row=1, column=1, sticky="w", padx=6)
        ttk.Label(form, text="PSP image").grid(row=2, column=0, sticky="w", pady=(8, 0))
        last_psp = remembered.get("psp_image", "")
        self.psp_image = tk.StringVar(value=last_psp if os.path.isfile(last_psp) else "")
        ttk.Entry(form, textvariable=self.psp_image).grid(row=2, column=1, sticky="ew", padx=6, pady=(8, 0))
        ttk.Button(form, text="Browse…", command=self.pick_psp_image).grid(row=2, column=2, pady=(8, 0))
        ttk.Label(form, text="Optional: SFA3 MAX (USA) for PSP, ISO, CSO or ZIP: adds Eagle, Maki, Yun, Ingrid",
                  style="Faint.TLabel").grid(row=3, column=1, sticky="w", padx=6)
        ttk.Label(form, text="Install to").grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.install = tk.StringVar(value=(after_update or {}).get("install") or remembered.get("install")
                                    or default_install())
        ttk.Entry(form, textvariable=self.install).grid(row=4, column=1, sticky="ew", padx=6, pady=(8, 0))
        ttk.Button(form, text="Browse…", command=self.pick_install).grid(row=4, column=2, pady=(8, 0))
        self.desktop = tk.BooleanVar(value=not UNDER_LAUNCHER)  # the launcher has its own shortcuts
        ttk.Checkbutton(form, text="Create a desktop shortcut", variable=self.desktop).grid(
            row=5, column=1, sticky="w", padx=6, pady=(6, 0))
        # an update does only what changed (pipeline.py); this does it all again
        self.full = tk.BooleanVar(value=False)
        self.full_box = ttk.Checkbutton(form, text="Rebuild everything (slower: only if an update misbehaves)",
                                        variable=self.full)
        self.full_box.grid(row=6, column=1, sticky="w", padx=6, pady=(2, 0))

        steps = ttk.LabelFrame(root, text="Progress")
        steps.pack(fill="x", **pad)
        self.marks, self.step_labels, self.skipped = {}, {}, set()
        for i, s in enumerate(pipeline.STEPS):
            mark = ttk.Label(steps, text="○", width=2)
            mark.grid(row=i, column=0, padx=(10, 4), pady=1)
            self.step_labels[s] = ttk.Label(steps, text=pipeline.STEP_NAMES[s])
            self.step_labels[s].grid(row=i, column=1, sticky="w")
            self.marks[s] = mark
        self.spinner = Spinner(steps, self.dark.get())
        self.current = None  # the step running
        self.bar = ttk.Progressbar(steps, maximum=1.0)
        self.bar.grid(row=len(pipeline.STEPS), column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 2))
        steps.columnconfigure(1, weight=1)
        self.status = ttk.Label(steps, text="Ready.", style="Muted.TLabel", wraplength=570)
        self.status.grid(row=len(pipeline.STEPS) + 1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))

        self.log_shown = tk.BooleanVar(value=False)
        toggles = ttk.Frame(root)
        toggles.pack(fill="x", padx=12)
        ttk.Checkbutton(toggles, text="Show details", variable=self.log_shown, command=self.toggle_log).pack(
            side="left")
        ttk.Checkbutton(toggles, text="Dark mode", variable=self.dark, command=self.toggle_dark).pack(side="right")
        self.log = tk.Text(root, height=8, wrap="word", state="disabled", font=("TkFixedFont", 9))
        apply_theme(root, self.dark.get(), self.log)

        buttons = ttk.Frame(root)
        buttons.pack(side="bottom", fill="x", padx=12, pady=12)
        self.convert_btn = ttk.Button(buttons, text="Convert", command=self.start)
        self.convert_btn.pack(side="right")
        self.play_btn = ttk.Button(buttons, text="Play", command=self.play, state="disabled")
        self.play_btn.pack(side="right", padx=6)
        self.folder_btn = ttk.Button(buttons, text="Open folder", command=self.open_folder, state="disabled")
        self.folder_btn.pack(side="right")
        self.steam_btn = ttk.Button(buttons, text="Add to Steam", command=self.add_to_steam, state="disabled")
        self.steam_btn.pack(side="left")
        self.root.after(100, self.poll)
        self.find_existing()
        if not self.image.get() and self.info and os.path.isfile(self.info.get("image") or ""):
            self.image.set(self.info["image"])  # the disc this install was made from
        self.install.trace_add("write", lambda *_: self.find_existing())
        self.image.trace_add("write", lambda *_: self.find_existing())
        self.psp_image.trace_add("write", lambda *_: self.show_skipped())
        if after_update:  # this is a new version the old one just downloaded
            threading.Thread(target=lambda: self_update.remove_old(after_update.get("old")), daemon=True).start()
            if self.info and self.info.get("gdi"):
                if not self.is_update():
                    self.image.set("")  # an update, never a conversion from another image
                if self.auto_update.get():
                    self.root.after(500, self.start)  # bring the game up to this version straight away
                else:
                    self.status.config(text=f"This app is now version {VERSION}. Press Update to rebuild your game "
                                            "with it (your saves and settings stay).")
        elif UNDER_LAUNCHER:  # RecompLauncher installs every release itself: no update check, no download
            self.status.config(text="RecompLauncher keeps this app up to date.")
        elif self_update.current_folder():
            threading.Thread(target=self.check_for_app_update, daemon=True).start()

    # ---------------- inputs ----------------

    def pick_image(self):
        p = filedialog.askopenfilename(title="Your disc image", filetypes=[
            ("Disc images", "*.gdi *.cue *.chd *.GDI *.CUE *.CHD"), ("All files", "*")])
        if p:
            self.image.set(p)
            save_settings(image=os.path.abspath(p))

    def pick_psp_image(self):
        p = filedialog.askopenfilename(title="Your PSP disc image (optional)", filetypes=[
            ("PSP disc images", "*.iso *.cso *.zip *.ISO *.CSO *.ZIP"), ("All files", "*")])
        if p:
            self.psp_image.set(p)
            save_settings(psp_image=os.path.abspath(p))

    def pick_install(self):
        p = filedialog.askdirectory(title="Install the game to", initialdir=os.path.dirname(self.install.get()))
        if p:
            self.install.set(os.path.join(p, "SFA3") if os.listdir(p) and os.path.basename(p) != "SFA3" else p)
            save_settings(install=os.path.abspath(self.install.get()))

    def find_existing(self):
        install = self.install.get().strip()
        exe = os.path.join(install, pipeline.exe_name("sfa3"))
        self.info = pipeline.install_info(install) if os.path.exists(exe) else None
        installed = os.path.exists(exe)
        self.game = exe if installed else None
        for b in (self.play_btn, self.folder_btn, self.steam_btn):
            b.config(state="normal" if installed else "disabled")
        can_update = self.is_update()
        self.convert_btn.config(text="Update" if can_update else "Convert")
        if can_update:
            self.full_box.grid()
        else:
            self.full_box.grid_remove()
            self.full.set(False)
        self.show_skipped()
        if not installed:
            self.status.config(text="Ready.")
        elif can_update:
            built = self.info.get("version", "?")
            self.status.config(text=f"Installed (version {built}). Update rebuilds it with version {VERSION}, "
                                    "keeping your saves and settings. Choose a different disc image only to convert "
                                    "from scratch.")
        else:
            self.status.config(text="Already installed. Press Convert to rebuild it from the chosen disc image."
                               if self.image.get().strip() else
                               "Already installed. Choose your disc image and press Convert to rebuild it.")

    def addon_wanted(self):
        """the PSP characters step runs: a PSP image chosen, or an update of an install that has them"""
        if self.psp_image.get().strip():
            return True
        return bool(self.is_update() and self.info and self.info.get("psp_characters"))

    def show_skipped(self):
        """strike through the steps that won't run (while nothing is running)"""
        if self.worker and self.worker.is_alive():
            return
        self.skipped = set() if self.addon_wanted() else {"addon"}
        for s in pipeline.STEPS:
            self.step_labels[s].config(text=pipeline.STEP_NAMES[s],
                                       style="Skip.TLabel" if s in self.skipped else "TLabel")

    def is_update(self):
        """An install to bring up to date: no image chosen, or the one it was made from."""
        if not (self.info and self.info.get("gdi")):
            return False
        image = self.image.get().strip()
        return not image or same_file(image, self.info.get("image"))

    def toggle_dark(self):
        apply_theme(self.root, self.dark.get(), self.log)
        self.spinner.recolor(self.dark.get())
        save_settings(dark=self.dark.get())

    def toggle_log(self):
        if self.log_shown.get():
            self.log.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        else:
            self.log.pack_forget()
        self.root.geometry("")  # grow / shrink to fit

    def add_log(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    # ---------------- converting ----------------

    def start(self):
        image, install = self.image.get().strip(), self.install.get().strip()
        psp = self.psp_image.get().strip()
        update = self.is_update()
        if not image and not update:
            return self.fail("Choose your disc image first.")
        if image and not os.path.exists(image):
            return self.fail("That disc image wasn't found.")
        if psp and not os.path.exists(psp):
            return self.fail("That PSP disc image wasn't found.")
        try:
            os.makedirs(install, exist_ok=True)
        except OSError as e:
            return self.fail(f"Can't create the install folder ({e.strerror}).")
        free, need = shutil.disk_usage(install).free / 2**30, UPDATE_GB if update else NEEDED_GB
        if free < need:
            return self.fail(f"Not enough free space: about {need} GB is needed while converting "
                             f"({free:.1f} GB free).")
        self.show_skipped()
        for s in pipeline.STEPS:
            self.marks[s].config(text="–" if s in self.skipped else "○", style="TLabel")
        self.convert_btn.config(state="disabled")
        self.play_btn.config(state="disabled")
        self.bar.config(value=0)
        save_settings(image=os.path.abspath(image) if image else None, install=os.path.abspath(install),
                      psp_image=os.path.abspath(psp) if psp else None)
        self.worker = threading.Thread(target=self.work, args=(None if update else image, install, self.desktop.get(),
                                                               psp or None, update and self.full.get()), daemon=True)
        self.worker.start()

    def work(self, image, install, desktop, psp_image=None, full=False):
        try:
            out = pipeline.run(image, progress=lambda st, f, m: self.events.put(("progress", st, f, m)),
                               log=lambda m: self.events.put(("log", m)),
                               skip=lambda st: self.events.put(("skip", st)), full=full,
                               paths=pipeline.Paths(install=install), toolchain="zig", psp_image=psp_image)
            if image is not None:  # an update keeps the shortcuts as the player left them
                try:
                    made = shortcuts.create_shortcuts(out, self.icon_for(out), desktop=desktop)
                    self.events.put(("log", "shortcuts: " + ", ".join(made)))
                except Exception as e:  # shortcuts are a convenience: never fail the install over them
                    self.events.put(("log", f"shortcuts: not created ({e})"))
            self.events.put(("done", out))
        except pipeline.SetupError as e:
            self.events.put(("error", str(e)))
        except Exception as e:  # anything unexpected: still tell the player
            self.events.put(("error", f"something went wrong: {e!r}"))

    def poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "progress":
                    _, st, frac, msg = ev
                    i = pipeline.STEPS.index(st)
                    if st in self.skipped:  # it runs after all (an install keeping the PSP characters' files)
                        self.skipped.discard(st)
                        self.step_labels[st].config(text=pipeline.STEP_NAMES[st], style="TLabel")
                    for s in pipeline.STEPS[:i]:
                        if s not in self.skipped:
                            self.marks[s].config(text="✔", style="Ok.TLabel")
                    self.marks[st].config(text="", style="TLabel")  # the spinner turns in its place
                    if self.current != st:
                        self.current = st
                        self.spinner.show(i)
                    self.bar.config(value=frac)
                    self.status.config(text=msg + (f"  {int(frac * 100)}%" if 0 < frac < 1 else ""))
                elif ev[0] == "log":
                    self.add_log(ev[1])
                elif ev[0] == "skip":  # nothing changed for this step since the last build: its work reused
                    st = ev[1]
                    self.skipped.add(st)
                    self.marks[st].config(text="–", style="TLabel")
                    self.step_labels[st].config(text=pipeline.STEP_NAMES[st] + " (unchanged)", style="Faint.TLabel")
                elif ev[0] == "done":
                    self.spinner.hide()
                    self.current = None
                    for s in pipeline.STEPS:
                        if s not in self.skipped:
                            self.marks[s].config(text="✔", style="Ok.TLabel")
                    self.game = ev[1]
                    self.bar.config(value=1)
                    self.status.config(text="Done! Press Play.", style="Muted.TLabel")
                    self.info = pipeline.install_info(self.install.get().strip())
                    self.convert_btn.config(text="Update" if self.is_update() else "Convert")
                    self.convert_btn.config(state="normal")
                    self.play_btn.config(state="normal")
                    self.folder_btn.config(state="normal")
                    self.steam_btn.config(state="normal")
                elif ev[0] == "app-update":
                    self.new_app = ev[1]
                    self.update_label.config(text=f"Version {ev[1][0]} of this app is available." + (
                        " The last try couldn't replace this app's files (something still had them open): "
                        "close anything else running from its folder and try again." if self.update_failed else ""))
                    self.update_bar.pack(after=self.subtitle, anchor="w", padx=12, pady=(0, 4))
                elif ev[0] == "app-progress":
                    self.update_label.config(text=ev[1])
                elif ev[0] == "app-ready":
                    self.update_label.config(text="Installing the new version… the app restarts by itself.")
                    self.root.update_idletasks()
                    try:
                        self_update.apply_and_restart(ev[1], self_update.current_folder(), self.install.get().strip())
                    except OSError as e:
                        self.update_btn.config(state="normal")
                        self.update_label.config(text=f"Couldn't install the new version ({e}).")
                        continue
                    self.root.destroy()
                    return
                elif ev[0] == "app-failed":
                    self.update_btn.config(state="normal")
                    self.update_label.config(text=ev[1])
                elif ev[0] == "steam":
                    self.steam_btn.config(state="normal")
                    if ev[1]:
                        self.status.config(text="Added to your Steam library, with artwork. Start Steam to see it.",
                                           style="Muted.TLabel")
                        self.add_log("steam: " + ", ".join(ev[2]))
                    else:
                        self.fail(ev[2])
                elif ev[0] == "error":
                    self.spinner.hide()
                    if self.current:
                        self.marks[self.current].config(text="✖", style="Err.TLabel")
                    self.current = None
                    self.convert_btn.config(state="normal")
                    self.fail(ev[1][:1].upper() + ev[1][1:])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def fail(self, msg):
        self.status.config(text=msg, style="Err.TLabel")
        self.add_log("error: " + msg)
        self.root.after(8000, lambda: self.status.config(style="Muted.TLabel"))

    # ---------------- this app's own updates ----------------

    def check_for_app_update(self):
        try:
            new = self_update.latest()
        except Exception:
            return  # offline, or GitHub unreachable: try again next time
        if new and self_update.parse(new[0]) > self_update.parse(VERSION):
            self.events.put(("app-update", new))

    def get_new_app(self):
        if UNDER_LAUNCHER or not self.new_app or (self.worker and self.worker.is_alive()):
            return
        self.update_btn.config(state="disabled")
        version, url = self.new_app
        app_dir = self_update.current_folder()

        def work():
            try:
                staged = self_update.stage(
                    url, version, app_dir,
                    progress=lambda d, t: self.events.put(("app-progress", f"Downloading version {version}… "
                                                           f"{d * 100 // t if t else d >> 20}{'%' if t else ' MB'}")))
                self.events.put(("app-ready", staged))
            except Exception as e:
                self.events.put(("app-failed", f"The download failed ({e}). Try again later."))
        threading.Thread(target=work, daemon=True).start()

    # ---------------- after ----------------

    @staticmethod
    def icon_for(exe):
        # Windows: the icon inside sfa3.exe; Linux: icon.png next to it
        return exe if os.name == "nt" else os.path.join(os.path.dirname(exe), "icon.png")

    def add_to_steam(self):
        if not self.game or not os.path.exists(self.game):
            return self.fail("Convert the game first.")
        if not shortcuts.steam_roots():
            return self.fail("Steam doesn't seem to be installed for this user.")
        running = shortcuts.steam_running()
        if running and not messagebox.askyesno(
                "Add to Steam", "Steam has to be closed while the game is added to your library.\n\n"
                                "Close Steam now? You can start it again right after."):
            return
        self.steam_btn.config(state="disabled")
        self.status.config(text="Closing Steam…" if running else "Adding to Steam…", style="Muted.TLabel")
        game = self.game

        def work():
            try:
                if running and not shortcuts.close_steam():
                    return self.events.put(("steam", False, "Steam didn't close. Close it yourself, then try again."))
                written = shortcuts.add_to_steam(game, self.icon_for(game))
                if written:
                    self.events.put(("steam", True, written))
                else:
                    self.events.put(("steam", False, "No Steam account found on this computer."))
            except Exception as e:
                self.events.put(("steam", False, f"Couldn't add the game to Steam ({e})."))
        threading.Thread(target=work, daemon=True).start()

    def play(self):
        if self.game and os.path.exists(self.game):
            subprocess.Popen([self.game], cwd=os.path.dirname(self.game))

    def open_folder(self):
        folder = self.install.get()
        if os.name == "nt":
            os.startfile(folder)  # noqa: S606 (opens Explorer)
        else:
            subprocess.Popen(["xdg-open", folder])


def convert_headless(image, install, psp_image=None, full=False):
    """SFA3-Setup --convert IMAGE FOLDER [PSP-IMAGE]: the same conversion without the window.
    SFA3-Setup --update FOLDER [--full]: update an install (image None); --full: everything again."""
    def show(step, frac, msg):
        print(f"\r[{pipeline.STEPS.index(step) + 1}/{len(pipeline.STEPS)}] {msg} {int(frac * 100)}%   ",
              end="", flush=True)

    def skipped(step):
        print(f"\r[{pipeline.STEPS.index(step) + 1}/{len(pipeline.STEPS)}] {pipeline.STEP_NAMES[step]}: unchanged")
    try:
        out = pipeline.run(image, progress=show, log=lambda m: None, paths=pipeline.Paths(install=install),
                           toolchain="zig", psp_image=psp_image, skip=skipped, full=full)
    except pipeline.SetupError as e:
        sys.exit(f"\nfailed: {e}")
    print(f"\ndone: {out}")


# ---------------- RecompLauncher ----------------
# recomplauncher.json (at the top of each download) has the launcher run `SFA3-Setup --prepare` to build the game
# from the player's disc, without a window, and `SFA3-Setup --play` to start it. The game is built in
# <data>/game (data: RecompLauncher's data folder, RECOMPLAUNCHER_DATA or --data=), so its saves, settings and
# log stay where the launcher backs them up, moves and uninstalls them.

# each step's share of the progress bar
STEP_SHARE = {"disc": 0.04, "extract": 0.04, "verify": 0.06, "recomp": 0.38, "addon": 0.16, "build": 0.30,
              "finish": 0.02}


def launcher_options(argv):
    """--key=value arguments (as the launcher passes them: one argument each) -> dict"""
    return {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in argv if a.startswith("--") and "=" in a}


def prepare(argv):
    """SFA3-Setup --prepare [--game=IMAGE] [--psp=PSP-IMAGE] [--data=FOLDER]: RecompLauncher's setup step.
    Prints `progress <0-1> <text>` lines (UTF-8); a wrong pick as `wrong-input <id> <reason>`. Without
    --game an existing build is brought up to date from the install's own copy of the disc (after every
    release, `keeps_copy`): when nothing changed, `progress 1 Already built` within seconds."""
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    opts = launcher_options(argv)
    data = opts.get("data") or LAUNCHER_DATA
    if not data:
        print("No data folder: run this from RecompLauncher (or give --data=FOLDER).")
        return 2
    install = os.path.join(os.path.abspath(data), "game")
    os.makedirs(os.path.join(install, "data"), exist_ok=True)
    # the compiler's own cache, with everything else the launcher keeps (not ~/.cache or AppData)
    os.environ["ZIG_GLOBAL_CACHE_DIR"] = os.path.join(os.path.abspath(data), "cache", "zig")
    image, psp = opts.get("game") or None, opts.get("psp") or None
    info = pipeline.install_info(install)
    # a run that was cut short (the launcher ends the whole process tree): nothing it recorded is trusted,
    # everything is built again from the install's copy of the disc
    marker = os.path.join(install, "data", "prepare-running")
    if os.path.exists(marker) and info:
        info.pop("stamps", None)
        with open(os.path.join(install, "data", "install.json"), "w") as f:
            json.dump(info, f, indent=1)
    if image and info and info.get("gdi") and not psp and same_file(image, info.get("image")):
        image = None  # the copy it was built from: brought up to date, not converted again
    if image is None and not (info and info.get("gdi")):
        print("The game isn't built yet: choose your Street Fighter Alpha 3 disc (USA, T-1203N).")
        return 1
    with open(marker, "w"):
        pass

    state = {"step": None, "working": False, "shown": None}

    def show(step, frac, msg):
        state["step"] = step
        heavy = step in ("extract", "recomp", "addon", "build") or (step in ("disc", "verify") and frac > 0)
        if not state["working"] and not heavy:
            if state["shown"] is None:  # checking: one number until there's work
                state["shown"] = "check"
                print("progress 0.01 Checking your copy")
            return
        state["working"] = True
        i = pipeline.STEPS.index(step)
        done = sum(STEP_SHARE[s] for s in pipeline.STEPS[:i]) + STEP_SHARE[step] * max(0.0, min(1.0, frac))
        line = f"progress {min(done, 0.99):.3f} {msg}"
        if line != state["shown"]:
            state["shown"] = line
            print(line)

    try:
        pipeline.run(image, progress=show, log=lambda m: None, paths=pipeline.Paths(install=install),
                     toolchain="zig", psp_image=psp)
    except pipeline.SetupError as e:
        step = state["step"]
        if image and step in ("disc", "extract", "verify"):
            print(f"wrong-input game {e}")
        elif psp and step == "addon":
            print(f"wrong-input psp {e}")
        else:
            print(f"Setup failed: {e}")
        return 1
    os.remove(marker)
    print("progress 1 " + ("Done" if state["working"] else "Already built"))
    return 0


def play(argv):
    """SFA3-Setup --play [--data=FOLDER] [game arguments]: starts the game --prepare built (RecompLauncher)."""
    data = launcher_options(argv).get("data") or LAUNCHER_DATA
    install = os.path.join(os.path.abspath(data), "game") if data else default_install()
    exe = os.path.join(install, pipeline.exe_name("sfa3"))
    if not os.path.exists(exe):
        print("The game isn't built yet: set it up first.", file=sys.stderr)
        return 1
    args = [a for a in argv if not a.startswith("--data=")]
    env = dict(os.environ)  # not this app's own libraries (PyInstaller): the game's
    if "LD_LIBRARY_PATH_ORIG" in env:
        env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
    else:
        env.pop("LD_LIBRARY_PATH", None)
    if os.name == "nt":
        return subprocess.call([exe] + args, cwd=install, env=env)
    os.chdir(install)
    os.execve(exe, [exe] + args, env)


def main():
    import multiprocessing
    multiprocessing.freeze_support()  # the packaged app started as the setup's second process (pipeline.AddonProcess)
    if len(sys.argv) >= 2 and sys.argv[1] == "--prepare":
        return prepare(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "--play":
        return play(sys.argv[2:])
    if len(sys.argv) in (4, 5) and sys.argv[1] == "--convert":
        return convert_headless(os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3]),
                                os.path.abspath(sys.argv[4]) if len(sys.argv) == 5 else None)
    if len(sys.argv) in (3, 4) and sys.argv[1] == "--update":
        return convert_headless(None, os.path.abspath(sys.argv[2]), full=sys.argv[3:] == ["--full"])
    after = None
    if len(sys.argv) == 4 and sys.argv[1] == "--after-update":  # started by the previous version
        after = {"old": sys.argv[2], "install": sys.argv[3]}
    root = tk.Tk()
    App(root, after_update=after, update_failed=sys.argv[1:] == ["--update-failed"])
    root.mainloop()


if __name__ == "__main__":
    sys.exit(main())
