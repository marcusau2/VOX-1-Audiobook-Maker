"""Shared look-and-feel and fast widgets for the VOX-1 GUI.

- Theme: one palette, one font family, consistent spacing.
- SmoothScrollableFrame: CTkScrollableFrame with eased, pixel-based wheel
  scrolling (the stock one jumps 20 px per notch on Windows and redraws on
  every step).
- ChapterTable: ttk.Treeview-based chapter list. Native widget, so a 200
  chapter book scrolls as smoothly as a 5 chapter one (the old list created
  4-5 canvas-drawn CTk widgets per chapter).
"""
import sys
import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------

FONT_FAMILY = "Segoe UI" if sys.platform.startswith("win") else ("SF Pro Text" if sys.platform == "darwin" else "Ubuntu")

BG = "#16181d"          # window background
SURFACE = "#1f2229"     # cards
SURFACE_2 = "#272b34"   # inputs / rows
BORDER = "#323743"
TEXT = "#e8eaed"
TEXT_MUTED = "#9aa0ab"
ACCENT = "#4f8cff"
ACCENT_HOVER = "#3d74d9"
SUCCESS = "#2fbf71"
SUCCESS_HOVER = "#25995a"
WARNING = "#f0a43a"
DANGER = "#e5534b"
DANGER_HOVER = "#c23f38"
NEUTRAL = "#3a3f4b"
NEUTRAL_HOVER = "#474d5b"

RADIUS = 10
PAD = 16


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def apply_theme():
    ctk.set_appearance_mode("Dark")
    ctk.set_default_color_theme("blue")


def card(master, title=None, subtitle=None, **kw):
    """A rounded surface with an optional title. Returns (frame, body)."""
    frame = ctk.CTkFrame(master, fg_color=SURFACE, corner_radius=RADIUS,
                         border_width=1, border_color=BORDER, **kw)
    frame.grid_columnconfigure(0, weight=1)
    row = 0
    if title:
        ctk.CTkLabel(frame, text=title, font=font(15, "bold"), text_color=TEXT,
                     anchor="w").grid(row=row, column=0, sticky="ew", padx=PAD, pady=(PAD - 2, 0))
        row += 1
    if subtitle:
        ctk.CTkLabel(frame, text=subtitle, font=font(12), text_color=TEXT_MUTED, anchor="w",
                     justify="left").grid(row=row, column=0, sticky="ew", padx=PAD, pady=(2, 0))
        row += 1
    body = ctk.CTkFrame(frame, fg_color="transparent")
    body.grid(row=row, column=0, sticky="nsew", padx=PAD, pady=(10, PAD))
    body.grid_columnconfigure(0, weight=1)
    frame.grid_rowconfigure(row, weight=1)
    return frame, body


def hint(master, text, wraplength=760):
    return ctk.CTkLabel(master, text=text, font=font(12), text_color=TEXT_MUTED,
                        anchor="w", justify="left", wraplength=wraplength)


def button(master, text, command=None, kind="primary", **kw):
    colors = {
        "primary": (ACCENT, ACCENT_HOVER, "white"),
        "success": (SUCCESS, SUCCESS_HOVER, "white"),
        "danger": (DANGER, DANGER_HOVER, "white"),
        "neutral": (NEUTRAL, NEUTRAL_HOVER, TEXT),
    }[kind]
    kw.setdefault("height", 36)
    kw.setdefault("corner_radius", 8)
    kw.setdefault("font", font(13, "bold"))
    return ctk.CTkButton(master, text=text, command=command, fg_color=colors[0],
                         hover_color=colors[1], text_color=colors[2],
                         text_color_disabled="#6b7280", **kw)


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

class TabHost(ctk.CTkFrame):
    """Minimal tab container. Unlike CTkTabview it doesn't reserve a row of
    height for its buttons: the switcher (`self.switcher`) can be placed
    anywhere, e.g. in the header bar. API mirrors CTkTabview: add/set/get."""

    def __init__(self, master, switcher_master, **kw):
        kw.setdefault("fg_color", "transparent")
        super().__init__(master, **kw)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._tabs, self._current = {}, None
        self._var = ctk.StringVar(value="")
        self.switcher = ctk.CTkSegmentedButton(
            switcher_master, values=[], variable=self._var, command=self.set,
            font=font(14, "bold"), height=32, fg_color=SURFACE_2, selected_color=ACCENT,
            selected_hover_color=ACCENT_HOVER, unselected_color=SURFACE_2,
            unselected_hover_color=NEUTRAL, text_color=TEXT)

    def add(self, name):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        self._tabs[name] = frame
        self.switcher.configure(values=list(self._tabs))
        if self._current is None:
            self.set(name)
        return frame

    def set(self, name):
        if name == self._current:
            return
        if self._current is not None:
            self._tabs[self._current].grid_forget()
        self._current = name
        self._tabs[name].grid(row=0, column=0, sticky="nsew")
        self._var.set(name)

    def get(self):
        return self._current


# ---------------------------------------------------------------------------
# Smooth scrolling
# ---------------------------------------------------------------------------

class SmoothScrollableFrame(ctk.CTkScrollableFrame):
    """CTkScrollableFrame with eased, pixel-based mouse-wheel scrolling.

    Wheel notches add to a target offset; an ~60 fps animation glides the
    view there. Scrolling over a text box scrolls the text box only.
    """

    PIXELS_PER_NOTCH = 110
    FRAME_MS = 12
    EASE = 0.28

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(*args, **kwargs)
        self._target_px = None
        self._anim_job = None

    def _content_height(self):
        region = self._parent_canvas.cget("scrollregion")
        try:
            return float(region.split()[3])
        except (IndexError, ValueError):
            return float(self._parent_canvas.winfo_height())

    def _mouse_wheel_all(self, event):
        if not self.check_if_master_is_canvas(event.widget):
            return
        # Let text boxes and tables handle their own wheel events.
        w = event.widget
        if isinstance(w, (tk.Text, ttk.Treeview, tk.Listbox)):
            return
        if self._shift_pressed:
            return super()._mouse_wheel_all(event)
        if self._parent_canvas.yview() == (0.0, 1.0):
            return

        total = self._content_height()
        view_h = self._parent_canvas.winfo_height()
        max_off = max(0.0, total - view_h)
        current = self._parent_canvas.yview()[0] * total
        if self._target_px is None:
            self._target_px = current
        if sys.platform.startswith("win"):
            notches = event.delta / 120.0
        elif sys.platform == "darwin":
            notches = event.delta / 3.0
        else:
            notches = event.delta / 120.0
        self._target_px = min(max_off, max(0.0, self._target_px - notches * self.PIXELS_PER_NOTCH))
        if self._anim_job is None:
            self._animate()

    def _animate(self):
        total = self._content_height()
        current = self._parent_canvas.yview()[0] * total
        diff = self._target_px - current
        if abs(diff) < 1.0:
            self._parent_canvas.yview_moveto(self._target_px / total if total else 0)
            self._target_px, self._anim_job = None, None
            return
        step = diff * self.EASE
        if abs(step) < 1.0:
            step = 1.0 if diff > 0 else -1.0
        self._parent_canvas.yview_moveto((current + step) / total if total else 0)
        self._anim_job = self.after(self.FRAME_MS, self._animate)

    def scroll_to_top(self):
        self._parent_canvas.yview_moveto(0)


# ---------------------------------------------------------------------------
# Chapter table
# ---------------------------------------------------------------------------

def ui_scale(widget):
    """CustomTkinter's DPI scale factor (1.5 on a 150% display). Native
    tk/ttk widgets don't get it automatically, so apply it to them by hand."""
    try:
        return ctk.ScalingTracker.get_widget_scaling(widget)
    except Exception:
        return 1.0


def style_treeview(root):
    s = ui_scale(root)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Vox.Treeview", background=SURFACE_2, fieldbackground=SURFACE_2,
                    foreground=TEXT, rowheight=int(30 * s), borderwidth=0, relief="flat",
                    font=(FONT_FAMILY, -int(14 * s)))
    style.map("Vox.Treeview", background=[("selected", ACCENT)], foreground=[("selected", "white")])
    style.configure("Vox.Treeview.Heading", background=SURFACE, foreground=TEXT_MUTED,
                    relief="flat", borderwidth=0, font=(FONT_FAMILY, -int(12 * s), "bold"),
                    padding=(int(8 * s), int(6 * s)))
    style.map("Vox.Treeview.Heading", background=[("active", SURFACE)])
    style.layout("Vox.Treeview", [("Vox.Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Vox.Vertical.TScrollbar", background=NEUTRAL, troughcolor=SURFACE_2,
                    bordercolor=SURFACE_2, arrowcolor=TEXT_MUTED, relief="flat", gripcount=0)
    style.map("Vox.Vertical.TScrollbar", background=[("active", NEUTRAL_HOVER)])


class ChapterTable(ctk.CTkFrame):
    """Fast chapter list: [✓] # Title Words (Music).

    Callbacks: on_select(idx), on_toggle(idx, enabled), on_music(idx, x, y).
    """

    CHECK_ON, CHECK_OFF = "☑", "☐"

    def __init__(self, master, on_select=None, on_toggle=None, on_music=None, **kw):
        super().__init__(master, fg_color=SURFACE_2, corner_radius=8, **kw)
        style_treeview(self.winfo_toplevel())
        self.on_select, self.on_toggle, self.on_music = on_select, on_toggle, on_music
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        cols = ("use", "num", "title", "words", "music")
        s = ui_scale(self)
        self.tree = ttk.Treeview(self, columns=cols, show="headings", style="Vox.Treeview",
                                 selectmode="browse")
        for c, text, w, anchor, stretch in [
            ("use", "", 34, "center", False), ("num", "#", 38, "center", False),
            ("title", "Chapter", 220, "w", True), ("words", "Words", 66, "e", False),
            ("music", "Music", 130, "w", False)]:
            self.tree.heading(c, text=text, anchor=anchor)
            self.tree.column(c, width=int(w * s), minwidth=int((w if not stretch else 120) * s),
                             anchor=anchor, stretch=stretch)
        self.tree.tag_configure("off", foreground="#6b7280")
        self.tree.tag_configure("odd", background="#2b2f39")

        sb = ctk.CTkScrollbar(self, orientation="vertical", command=self.tree.yview,
                              button_color=NEUTRAL, button_hover_color=NEUTRAL_HOVER)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        sb.grid(row=0, column=1, sticky="ns", padx=(2, 4), pady=6)
        self._scale = s

        self.tree.bind("<Configure>", lambda e: self._fit_title())
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<space>", self._on_space)
        self._enabled = []
        self.show_music = False

    def set_rows(self, rows, show_music=False):
        """rows: list of (num, title, words, enabled, music_name)."""
        self.tree.delete(*self.tree.get_children())
        self._enabled = []
        self.show_music = show_music
        self.tree.configure(displaycolumns=("use", "num", "title", "words", "music") if show_music
                            else ("use", "num", "title", "words"))
        # Re-fit the stretchy title column so a newly shown Music column fits.
        self.after_idle(self._fit_title)
        for i, (num, title, words, enabled, music) in enumerate(rows):
            self._enabled.append(bool(enabled))
            self.tree.insert("", "end", iid=str(i), values=(
                self.CHECK_ON if enabled else self.CHECK_OFF, num, title, f"{words:,}", music or ""),
                tags=self._tags(i))

    COLUMN_WIDTHS = {"use": 34, "num": 38, "title": 220, "words": 66, "music": 130}

    def _check_scale(self):
        """Re-apply fonts/row height/column widths if the DPI scale changed
        (e.g. the window was dragged to a monitor with different scaling)."""
        s = ui_scale(self)
        if abs(s - self._scale) < 0.01:
            return
        self._scale = s
        style_treeview(self.winfo_toplevel())
        for c, w in self.COLUMN_WIDTHS.items():
            self.tree.column(c, width=int(w * s), minwidth=int((120 if c == "title" else w) * s))

    def _fit_title(self):
        """Give the title column all width not used by the fixed columns."""
        self._check_scale()
        total = self.tree.winfo_width()
        shown = self.tree["displaycolumns"]
        if total <= 1 or not shown or shown[0] == "#all":
            return
        fixed = sum(int(self.tree.column(c, "width")) for c in shown if c != "title")
        self.tree.column("title", width=max(int(120 * self._scale), total - fixed - 4))

    def _tags(self, i):
        tags = []
        if i % 2:
            tags.append("odd")
        if not self._enabled[i]:
            tags.append("off")
        return tags

    def set_enabled(self, idx, enabled):
        self._enabled[idx] = bool(enabled)
        self.tree.set(str(idx), "use", self.CHECK_ON if enabled else self.CHECK_OFF)
        self.tree.item(str(idx), tags=self._tags(idx))

    def set_all(self, enabled):
        for i in range(len(self._enabled)):
            self.set_enabled(i, enabled)

    def set_title(self, idx, title):
        self.tree.set(str(idx), "title", title)

    def set_words(self, idx, words):
        self.tree.set(str(idx), "words", f"{words:,}")

    def set_music(self, idx, name):
        self.tree.set(str(idx), "music", name)

    def enabled(self, idx):
        return self._enabled[idx]

    def _toggle(self, idx):
        self.set_enabled(idx, not self._enabled[idx])
        if self.on_toggle:
            self.on_toggle(idx, self._enabled[idx])

    def _on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        row, col = self.tree.identify_row(event.y), self.tree.identify_column(event.x)
        if not row:
            return
        name = self.tree["displaycolumns"][int(col[1:]) - 1]
        if name == "use":
            self._toggle(int(row))
            return "break" if self.tree.selection() == (row,) else None
        if name == "music" and self.on_music:
            self.on_music(int(row), event.x_root, event.y_root)

    def _on_space(self, _event):
        sel = self.tree.selection()
        if sel:
            self._toggle(int(sel[0]))
        return "break"

    def _on_select(self, _event):
        sel = self.tree.selection()
        if sel and self.on_select:
            self.on_select(int(sel[0]))

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self._enabled = []
