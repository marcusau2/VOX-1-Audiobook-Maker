import customtkinter as ctk
import tkinter as tk
from tkinter import ttk
import threading
import os
import sys
import json
import traceback
import queue
import time
from tkinter import filedialog, messagebox

from backend import AudioEngine
import ui_theme as T

T.apply_theme()


class Vox1App(ctk.CTk):
    LOG_MAX_LINES = 3000
    SETTINGS_VERSION = 2

    def __init__(self):
        super().__init__(fg_color=T.BG)

        self.title("VOX-1 Audiobook Maker")
        self._ui_queue = queue.Queue()

        # Grid Layout
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0)
        
        # State
        self.engine = None
        self.master_voice_path = None
        self.preview_path = None
        self.book_path = None
        self.book_is_json = False  # Track if loaded book is JSON manifest
        self.book_metadata = None  # Store JSON metadata (title, author, chapter count)
        self.stop_event = threading.Event()
        self.is_rendering = False

        # BookSmith state
        self.booksmith_data = None  # Stores BookData object from BookSmith
        self.chapter_music_choice = {}  # chapter_idx -> track_idx (per-chapter music)
        self.current_preview_chapter_idx = None  # Track which chapter is being previewed
        self._render_started = None

        # Background music state
        self.bg_music_enabled = False
        self.bg_music_tracks = []           # list of file paths
        self.bg_music_track_widgets = []    # list of (label, remove_btn) tuples
        self.bg_music_mode = "simple"       # "simple" or "per_chapter"
        self.bg_music_volume_db = -25
        self.bg_music_fade_ms = 3000
        self.bg_music_chapter_map = {}      # chapter_idx → track_idx (populated by BookSmith)
        
        self.settings_file = "user_settings.json"
        self.settings = self._load_settings()
        
        self._fit_window_to_screen()
        self._setup_ui()
        self.after(40, self._pump_ui)
        self.after(300, self._init_from_settings)

    def _load_settings(self):
        defaults = self._default_settings()
        try:
            if os.path.exists(self.settings_file):
                with open(self.settings_file, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                # One-time migration of settings from older versions: their
                # defaults (batch 10, chunk 250) measured ~1.7x slower than the
                # current ones.
                if saved.get("settings_version", 1) < Vox1App.SETTINGS_VERSION:
                    saved["batch_size"] = defaults["batch_size"]
                    saved["chunk_size"] = defaults["chunk_size"]
                    saved["settings_version"] = Vox1App.SETTINGS_VERSION
                # Chunks above ~450 chars trigger OmniVoice's internal re-split
                # (audible seams).
                if saved.get("chunk_size", 400) > 450:
                    saved["chunk_size"] = 400
                defaults.update(saved)
        except Exception:
            pass
        return defaults

    @staticmethod
    def _default_settings():
        return {
            "settings_version": Vox1App.SETTINGS_VERSION,
            "last_voice": None,
            "language": "English",
            "quality_check": True,
            "pronunciations": {},
            "batch_size": 2,
            "chunk_size": 400,
            "guidance_scale": 2.0,
            "num_step": 32,
            "speed": 1.0,
            "show_vram": True,
            "show_timing": True,
            "debug_mode": False,
            "smart_import": True,
            # Background music
            "bg_music_enabled": False,
            "bg_music_tracks": [],
            "bg_music_mode": "simple",
            "bg_music_volume_db": -25,
            "bg_music_fade_ms": 3000,
            "bg_music_random": False,
        }

    def _save_settings(self):
        try:
            self.settings["last_voice"] = self.master_voice_path
            if hasattr(self, 'language_var'):
                self.settings["language"] = self.language_var.get().strip() or "English"
            if hasattr(self, 'quality_check_var'):
                self.settings["quality_check"] = self.quality_check_var.get()
            if hasattr(self, 'batch_size_var'):
                self.settings["batch_size"] = int(self.batch_size_var.get())
            if hasattr(self, 'chunk_size_var'):
                self.settings["chunk_size"] = int(self.chunk_size_var.get())
            if hasattr(self, 'guidance_scale_var'):
                self.settings["guidance_scale"] = float(self.guidance_scale_var.get())
            if hasattr(self, 'num_step_var'):
                self.settings["num_step"] = int(self.num_step_var.get())
            if hasattr(self, 'speed_var'):
                self.settings["speed"] = float(self.speed_var.get())
            if hasattr(self, 'show_vram_var'):
                self.settings["show_vram"] = self.show_vram_var.get()
            if hasattr(self, 'show_timing_var'):
                self.settings["show_timing"] = self.show_timing_var.get()
            if hasattr(self, 'debug_mode_var'):
                self.settings["debug_mode"] = self.debug_mode_var.get()
            if hasattr(self, 'smart_import_var'):
                self.settings["smart_import"] = self.smart_import_var.get()
            # Background music
            self.settings["bg_music_enabled"] = self.bg_music_enabled
            self.settings["bg_music_tracks"] = self.bg_music_tracks
            self.settings["bg_music_mode"] = self.bg_music_mode
            self.settings["bg_music_volume_db"] = self.bg_music_volume_db
            self.settings["bg_music_fade_ms"] = self.bg_music_fade_ms
            self.settings["bg_music_random"] = self.bg_random_var.get() if hasattr(self, 'bg_random_var') else False
            with open(self.settings_file, 'w', encoding='utf-8') as f:
                json.dump(self.settings, f, indent=2)
        except Exception as e:
            print(f"Could not save settings: {e}")

    def _init_from_settings(self):
        self._start_engine_thread()

        # Restore background music settings
        self.bg_music_enabled = self.settings.get("bg_music_enabled", False)
        self.bg_music_tracks = [t for t in self.settings.get("bg_music_tracks", []) if os.path.exists(t)]
        self.bg_music_mode = self.settings.get("bg_music_mode", "simple")
        self.bg_music_volume_db = self.settings.get("bg_music_volume_db", -25)
        self.bg_music_fade_ms = self.settings.get("bg_music_fade_ms", 3000)
        self.bg_music_random = self.settings.get("bg_music_random", False)

        last_voice = self.settings.get("last_voice")
        if last_voice and os.path.exists(last_voice):
            self.master_voice_path = last_voice
            self._set_voice_status(True, os.path.basename(last_voice))
            self.log(f"Restored previous voice: {os.path.basename(last_voice)}")

        # Restore background music UI after a short delay (widgets need to exist)
        self.after(100, self._update_bg_music_ui_from_state)

        smart_import_enabled = self.settings.get("smart_import", True)
        self.smart_import_var.set(smart_import_enabled)
        self.studio_smart_import_var.set(smart_import_enabled)

    # ------------------------------------------------------------------
    # Thread-safe UI updates
    # ------------------------------------------------------------------

    def ui(self, fn):
        """Run fn on the Tk main thread. Safe to call from worker threads
        (Tkinter itself is not thread-safe)."""
        self._ui_queue.put(fn)

    def _pump_ui(self):
        try:
            # Batch log lines into one textbox write per tick (fast, no flicker).
            lines = []
            for _ in range(500):
                try:
                    item = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                if isinstance(item, str):
                    lines.append(item)
                else:
                    if lines:
                        self._write_log(lines)
                        lines = []
                    try:
                        item()
                    except Exception:
                        traceback.print_exc()
            if lines:
                self._write_log(lines)
        finally:
            self.after(40, self._pump_ui)

    def _write_log(self, lines):
        print("\n".join(lines), flush=True)
        box = self.log_box
        box.configure(state="normal")
        box.insert("end", "\n".join(lines) + "\n")
        # Keep the log bounded so it never slows the UI down.
        total = int(box.index("end-1c").split(".")[0])
        if total > self.LOG_MAX_LINES:
            box.delete("1.0", f"{total - self.LOG_MAX_LINES}.0")
        box.see("end")
        box.configure(state="disabled")
        last = next((l for l in reversed(lines) if l.strip()), "").strip().splitlines()
        if last:
            text = last[-1]
            self.log_last_label.configure(text=text if len(text) <= 150 else text[:147] + "...")

    def log(self, message):
        self._ui_queue.put(str(message))

    def set_status(self, text, state="idle"):
        colors = {"idle": T.TEXT_MUTED, "busy": T.WARNING, "ready": T.SUCCESS, "error": T.DANGER}
        def _apply():
            self.status_bar.configure(text=text)
            self.engine_pill.configure(text_color=colors.get(state, T.TEXT_MUTED))
        self.ui(_apply)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    TAB_LAB, TAB_BOOK, TAB_STUDIO, TAB_SETTINGS = "  Voice Lab  ", "  BookSmith  ", "  Studio  ", "  Settings  "

    def _setup_ui(self):
        # Header (also carries the status line, to save a row of height)
        self.header_frame = ctk.CTkFrame(self, corner_radius=0, fg_color=T.SURFACE)
        self.header_frame.grid(row=0, column=0, sticky="ew")
        # Header: logo | subtitle | tab switcher | status | engine state.
        # The tab buttons live here so tabs don't cost a row of height.
        self.header_frame.grid_columnconfigure(2, weight=1)
        ctk.CTkLabel(self.header_frame, text="VOX-1", font=T.font(19, "bold"),
                     text_color=T.ACCENT).grid(row=0, column=0, padx=(16, 8), pady=8)
        self.header_label = ctk.CTkLabel(self.header_frame, text="Audiobook Studio",
                                         font=T.font(13), text_color=T.TEXT_MUTED)
        self.header_label.grid(row=0, column=1, sticky="w", padx=(0, 12))
        self.status_bar = ctk.CTkLabel(self.header_frame, text="Loading OmniVoice engine...", anchor="e",
                                       font=T.font(12), text_color=T.TEXT_MUTED)
        self.status_bar.grid(row=0, column=3, sticky="e", padx=(12, 8))
        self.engine_pill = ctk.CTkLabel(self.header_frame, text="●  Engine", font=T.font(13, "bold"),
                                        text_color=T.WARNING)
        self.engine_pill.grid(row=0, column=4, padx=(4, 16))

        # Tabs
        self.tab_view = T.TabHost(self, switcher_master=self.header_frame)
        self.tab_view.grid(row=1, column=0, sticky="nsew", padx=12, pady=(8, 6))
        self.tab_view.switcher.grid(row=0, column=2, pady=6)

        self.tab_lab = self.tab_view.add(self.TAB_LAB)
        self.tab_booksmith = self.tab_view.add(self.TAB_BOOK)
        self.tab_studio = self.tab_view.add(self.TAB_STUDIO)
        self.tab_advanced = self.tab_view.add(self.TAB_SETTINGS)

        self._setup_lab_tab()
        self._setup_booksmith_tab()
        self._setup_studio_tab()
        self._setup_advanced_tab()

        # Activity log: a slim bar showing the latest line; expands on demand.
        self.log_frame = ctk.CTkFrame(self, fg_color=T.SURFACE, corner_radius=T.RADIUS,
                                      border_width=1, border_color=T.BORDER)
        self.log_frame.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.log_frame.grid_columnconfigure(1, weight=1)
        self.log_label = ctk.CTkLabel(self.log_frame, text="Activity Log", font=T.font(12, "bold"),
                                      text_color=T.TEXT_MUTED)
        self.log_label.grid(row=0, column=0, sticky="w", padx=(12, 8), pady=4)
        self.log_last_label = ctk.CTkLabel(self.log_frame, text="", font=T.font(12), text_color=T.TEXT_MUTED,
                                           anchor="w")
        self.log_last_label.grid(row=0, column=1, sticky="ew")
        self.log_toggle_btn = ctk.CTkButton(self.log_frame, text="Show ▴", width=70, height=24,
                                            font=T.font(12), fg_color="transparent", hover_color=T.SURFACE_2,
                                            text_color=T.TEXT_MUTED, command=lambda: self._toggle_log(user=True))
        self.log_toggle_btn.grid(row=0, column=2, padx=8, pady=4)
        self.log_box = ctk.CTkTextbox(self.log_frame, height=110, font=ctk.CTkFont(family="Consolas", size=12),
                                      fg_color=T.BG, text_color="#c9d1d9", corner_radius=8, wrap="word")
        self.log_box.configure(state="disabled")
        self._log_expanded = False
        self._log_user_choice = self.settings.get("log_expanded")  # None = automatic

        # Re-layout whenever the window size (or DPI) changes.
        self._layout_job = None
        self._layout_state = {}
        self.bind("<Configure>", self._on_window_configure, add="+")
        self.after(150, self._apply_responsive_layout)

    # ------------------------------------------------------------------
    # Responsive layout
    # ------------------------------------------------------------------

    def _fit_window_to_screen(self):
        """Pick a window size that fits any screen and scaling: never larger
        than the screen, maximized when the screen is small."""
        s = T.ui_scale(self)
        sw, sh = self.winfo_screenwidth() / s, self.winfo_screenheight() / s
        w, h = int(min(1320, sw * 0.92)), int(min(1000, sh * 0.88))
        self.minsize(int(min(820, sw * 0.9)), int(min(520, sh * 0.8)))
        x, y = max(0, int((sw - w) / 2)), max(0, int((sh - h) / 2 - 20))
        self.geometry(f"{w}x{h}+{x}+{y}")
        if (sh < 860 or sw < 1100) and sys.platform.startswith("win"):
            self.after(50, lambda: self.state("zoomed"))

    def _on_window_configure(self, event):
        if event.widget is not self:
            return
        if self._layout_job is not None:
            self.after_cancel(self._layout_job)
        self._layout_job = self.after(60, self._apply_responsive_layout)

    def _apply_responsive_layout(self):
        """Switch layouts based on the space actually available (in DPI-scaled
        units), so the app works on any display size and scaling setting."""
        self._layout_job = None
        s = T.ui_scale(self)
        w, h = self.winfo_width() / s, self.winfo_height() / s
        if w < 50 or h < 50:
            return
        state = {
            "log": self._log_user_choice if self._log_user_choice is not None else h >= 820,
            "book_stacked": w < 1060,
            "studio_cols": 2 if w >= 940 else 1,
            "lab_cols": 4 if w >= 900 else 2,
            "header": "full" if w >= 1240 else ("medium" if w >= 980 else "compact"),
        }
        prev, self._layout_state = self._layout_state, state
        if prev.get("log") != state["log"]:
            self._toggle_log(expanded=state["log"])
        if prev.get("book_stacked") != state["book_stacked"]:
            self._layout_booksmith(state["book_stacked"])
        if prev.get("studio_cols") != state["studio_cols"]:
            self._layout_studio(state["studio_cols"])
        if prev.get("lab_cols") != state["lab_cols"]:
            self._layout_design_dropdowns(state["lab_cols"])
        if prev.get("header") != state["header"]:
            # Narrow windows: drop the subtitle, then the status text (the
            # coloured engine indicator still shows the state).
            if state["header"] == "full":
                self.header_label.grid()
                self.status_bar.grid()
            elif state["header"] == "medium":
                self.header_label.grid_remove()
                self.status_bar.grid()
            else:
                self.header_label.grid_remove()
                self.status_bar.grid_remove()

    def _toggle_log(self, expanded=None, user=False):
        self._log_expanded = (not self._log_expanded) if expanded is None else bool(expanded)
        if user:
            self._log_user_choice = self._log_expanded
            self.settings["log_expanded"] = self._log_expanded
            self._layout_state["log"] = self._log_expanded
        if self._log_expanded:
            self.log_box.grid(row=1, column=0, columnspan=3, sticky="ew", padx=8, pady=(0, 8))
            self.log_toggle_btn.configure(text="Hide ▾")
            self.log_box.see("end")
        else:
            self.log_box.grid_remove()
            self.log_toggle_btn.configure(text="Show ▴")

    def _layout_studio(self, cols):
        vcard, bcard, mcard, rcard = self._studio_cards
        for c in self._studio_cards:
            c.grid_forget()
        if cols == 2:
            vcard.grid(row=0, column=0, sticky="nsew", padx=(6, 5), pady=(6, 10))
            bcard.grid(row=0, column=1, sticky="nsew", padx=(5, 6), pady=(6, 10))
            mcard.grid(row=1, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 10))
            rcard.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 10))
        else:
            for r, c in enumerate((vcard, bcard, mcard, rcard)):
                c.grid(row=r, column=0, columnspan=2, sticky="ew", padx=6, pady=(6 if r == 0 else 0, 10))

    def _layout_design_dropdowns(self, cols):
        for col in range(4):
            self._design_row.grid_columnconfigure(col, weight=1 if col < cols else 0)
        for i, (label, menu) in enumerate(self._design_widgets):
            r, c = divmod(i, cols)
            label.grid(row=r * 2, column=c, sticky="w", padx=(0, 10), pady=(6 if r else 0, 0))
            menu.grid(row=r * 2 + 1, column=c, sticky="ew", padx=(0, 10), pady=(2, 0))

    # ------------------------------------------------------------------
    # Voice Lab
    # ------------------------------------------------------------------

    DESIGN_OPTIONS = {
        "Gender": ["male", "female"],
        "Age": ["child", "teenager", "young adult", "middle-aged", "elderly"],
        "Pitch": ["very low pitch", "low pitch", "moderate pitch", "high pitch", "very high pitch"],
        "Accent": ["american accent", "british accent", "australian accent", "canadian accent",
                   "indian accent", "chinese accent", "japanese accent", "korean accent",
                   "portuguese accent", "russian accent"],
    }

    def _setup_lab_tab(self):
        self.tab_lab.grid_columnconfigure(0, weight=1)
        self.tab_lab.grid_rowconfigure(0, weight=1)
        self.lab_scroll = T.SmoothScrollableFrame(self.tab_lab)
        self.lab_scroll.grid(row=0, column=0, sticky="nsew")
        self.lab_scroll.grid_columnconfigure(0, weight=1)

        # Mode
        mode_card, mode_body = T.card(self.lab_scroll, "Create a voice",
                                      "Design a new voice from attributes, or clone one from a recording.")
        mode_card.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 10))
        self.mode_var = ctk.StringVar(value="design")
        self._mode_seg_var = ctk.StringVar(value="Design a voice")
        self.mode_seg = ctk.CTkSegmentedButton(
            mode_body, values=["Design a voice", "Clone a voice"], variable=self._mode_seg_var,
            command=lambda v: (self.mode_var.set("design" if v.startswith("Design") else "clone"),
                               self._update_lab_mode()),
            font=T.font(13, "bold"), height=34, selected_color=T.ACCENT,
            selected_hover_color=T.ACCENT_HOVER, unselected_color=T.SURFACE_2)
        self.mode_seg.grid(row=0, column=0, sticky="w")

        # Design
        self.design_frame, design_body = T.card(self.lab_scroll, "Voice attributes",
            "Pick attributes (OmniVoice's voice design uses these exact terms). Leave on 'Any' to let the model choose.")
        self.design_vars = {}
        self._design_widgets = []
        row = self._design_row = ctk.CTkFrame(design_body, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew")
        for name, opts in self.DESIGN_OPTIONS.items():
            label = ctk.CTkLabel(row, text=name, font=T.font(12), text_color=T.TEXT_MUTED)
            var = ctk.StringVar(value="Any")
            self.design_vars[name] = var
            menu = ctk.CTkOptionMenu(row, values=["Any"] + opts, variable=var, command=lambda _v: self._compose_design(),
                                     font=T.font(12), fg_color=T.SURFACE_2, button_color=T.NEUTRAL,
                                     button_hover_color=T.NEUTRAL_HOVER, dynamic_resizing=False)
            self._design_widgets.append((label, menu))
        self._layout_design_dropdowns(4)
        self.design_whisper_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(design_body, text="Whisper", variable=self.design_whisper_var,
                        command=self._compose_design, font=T.font(12)).grid(row=1, column=0, sticky="w", pady=(10, 4))
        ctk.CTkLabel(design_body, text="Attribute string (editable)", font=T.font(12),
                     text_color=T.TEXT_MUTED).grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.desc_entry = ctk.CTkTextbox(design_body, height=40, font=T.font(13), fg_color=T.SURFACE_2)
        self.desc_entry.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self.desc_entry.insert("0.0", "male, moderate pitch, american accent")
        self.design_vars["Gender"].set("male")
        self.design_vars["Pitch"].set("moderate pitch")
        self.design_vars["Accent"].set("american accent")

        # Clone
        self.clone_frame, clone_body = T.card(self.lab_scroll, "Reference recording",
            "5-10 seconds of clean speech works best. Smart Import picks a clean stretch that starts and ends on a pause.")
        clone_row = ctk.CTkFrame(clone_body, fg_color="transparent")
        clone_row.grid(row=0, column=0, sticky="ew")
        self.file_btn = T.button(clone_row, "Choose Audio File...", self._choose_ref_file, kind="neutral", width=180)
        self.file_btn.pack(side="left")
        self.ref_file_path_label = ctk.CTkLabel(clone_row, text="No file selected", text_color=T.TEXT_MUTED,
                                                font=T.font(12))
        self.ref_file_path_label.pack(side="left", padx=12)
        self.smart_import_var = ctk.BooleanVar(value=True)
        self.smart_import_checkbox = ctk.CTkCheckBox(clone_body, text="Smart Import (auto-select the best clip)",
                                                     variable=self.smart_import_var, font=T.font(12))
        self.smart_import_checkbox.grid(row=1, column=0, sticky="w", pady=(10, 0))

        # Preview
        prev_card, prev_body = T.card(self.lab_scroll, "Preview")
        prev_card.grid(row=3, column=0, sticky="ew", padx=6, pady=(0, 10))
        self.preview_entry = ctk.CTkEntry(prev_body, font=T.font(13), height=36, fg_color=T.SURFACE_2)
        self.preview_entry.grid(row=0, column=0, sticky="ew")
        self.preview_entry.insert(0, "The old lighthouse stood alone on the cliff, its light sweeping slowly across the dark water.")
        self.action_frame = ctk.CTkFrame(prev_body, fg_color="transparent")
        self.action_frame.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.gen_btn = T.button(self.action_frame, "Generate Preview", self._generate_preview, state="disabled", width=170)
        self.gen_btn.pack(side="left")
        self.play_btn = T.button(self.action_frame, "▶  Play", self._play_preview, kind="neutral", state="disabled", width=100)
        self.play_btn.pack(side="left", padx=10)
        self.save_master_btn = T.button(self.action_frame, "Save as Master Voice", self._save_master,
                                        kind="success", state="disabled", width=190)
        self.save_master_btn.pack(side="right")

        self._update_lab_mode()

    def _compose_design(self):
        parts = [v.get() for v in self.design_vars.values() if v.get() != "Any"]
        if self.design_whisper_var.get():
            parts.append("whisper")
        self.desc_entry.delete("0.0", "end")
        self.desc_entry.insert("0.0", ", ".join(parts))

    def _update_lab_mode(self):
        if self.mode_var.get() == "design":
            self.clone_frame.grid_forget()
            self.design_frame.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 10))
        else:
            self.design_frame.grid_forget()
            self.clone_frame.grid(row=2, column=0, sticky="ew", padx=6, pady=(0, 10))

    # ------------------------------------------------------------------
    # BookSmith
    # ------------------------------------------------------------------

    def _setup_booksmith_tab(self):
        tab = self.tab_booksmith
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        # Toolbar (one compact row: open, book info, selection, actions)
        bar = ctk.CTkFrame(tab, fg_color=T.SURFACE, corner_radius=T.RADIUS, border_width=1, border_color=T.BORDER)
        bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 8))
        bar.grid_columnconfigure(1, weight=1)
        self.load_epub_btn = T.button(bar, "Open EPUB / PDF...", self._load_epub_pdf, width=160)
        self.load_epub_btn.grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=10)
        self.booksmith_file_label = ctk.CTkLabel(bar, text="No book loaded", font=T.font(14, "bold"), anchor="w")
        self.booksmith_file_label.grid(row=0, column=1, sticky="sw", pady=(8, 0))
        self.booksmith_info_label = ctk.CTkLabel(bar, text="Open a book to split it into chapters, then review and edit the text.",
                                                 font=T.font(12), text_color=T.TEXT_MUTED, anchor="w")
        self.booksmith_info_label.grid(row=1, column=1, sticky="nw", pady=(0, 8))
        actions = ctk.CTkFrame(bar, fg_color="transparent")
        actions.grid(row=0, column=2, rowspan=2, padx=(8, 12))
        self.select_all_btn = T.button(actions, "All", self._select_all_chapters, kind="neutral", width=56, state="disabled")
        self.select_all_btn.pack(side="left", padx=(0, 6))
        self.deselect_all_btn = T.button(actions, "None", self._deselect_all_chapters, kind="neutral", width=64, state="disabled")
        self.deselect_all_btn.pack(side="left", padx=(0, 12))
        self.process_booksmith_btn = T.button(actions, "Send to Studio  →", self._process_booksmith_to_studio,
                                              kind="success", state="disabled", width=170)
        self.process_booksmith_btn.pack(side="left")

        # Main area: chapter list and editor in a resizable split. The split is
        # side-by-side on wide windows and stacked on narrow ones; drag the
        # divider to give either side more room.
        s = T.ui_scale(self)
        self.bs_paned = tk.PanedWindow(tab, orient="horizontal", bg=T.BG, bd=0, sashwidth=int(10 * s),
                                       sashrelief="flat", showhandle=False, opaqueresize=True, sashcursor="sb_h_double_arrow")
        self.bs_paned.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))

        left = ctk.CTkFrame(self.bs_paned, fg_color=T.SURFACE, corner_radius=T.RADIUS, border_width=1, border_color=T.BORDER)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(left, text="Chapters", font=T.font(14, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w", padx=12, pady=(8, 0))
        self.chapter_hint = ctk.CTkLabel(left, text="☐ include  ·  select to edit", font=T.font(11),
                                         text_color=T.TEXT_MUTED, anchor="e")
        self.chapter_hint.grid(row=0, column=0, sticky="e", padx=12, pady=(8, 0))
        self.chapter_table = T.ChapterTable(left, on_select=self._show_chapter_preview,
                                            on_toggle=self._on_chapter_toggle, on_music=self._pick_chapter_music)
        self.chapter_table.grid(row=1, column=0, sticky="nsew", padx=8, pady=(6, 4))
        self.booksmith_selection_label = ctk.CTkLabel(left, text="", font=T.font(11), text_color=T.TEXT_MUTED, anchor="w")
        self.booksmith_selection_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        right = ctk.CTkFrame(self.bs_paned, fg_color=T.SURFACE, corner_radius=T.RADIUS, border_width=1, border_color=T.BORDER)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(right, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 6))
        head.grid_columnconfigure(0, weight=1)
        self.chapter_title_entry = ctk.CTkEntry(head, font=T.font(13, "bold"), height=32, fg_color=T.SURFACE_2,
                                                placeholder_text="Chapter title")
        self.chapter_title_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.discard_chapter_btn = T.button(head, "Discard", self._discard_chapter_changes, kind="neutral", width=80,
                                            height=32, state="disabled")
        self.discard_chapter_btn.grid(row=0, column=1, padx=(0, 6))
        self.save_chapter_btn = T.button(head, "Save", self._save_chapter_changes, kind="success", width=70,
                                         height=32, state="disabled")
        self.save_chapter_btn.grid(row=0, column=2)
        self.chapter_preview_box = ctk.CTkTextbox(right, font=T.font(13), wrap="word", fg_color=T.SURFACE_2,
                                                  corner_radius=8)
        self.chapter_preview_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 4))
        self.chapter_preview_box.insert("1.0", "Select a chapter to read and edit its text here.")
        self.chapter_preview_box.configure(state="disabled")
        self.chapter_stats_label = ctk.CTkLabel(right, anchor="w", text="", font=T.font(11), text_color=T.TEXT_MUTED)
        self.chapter_stats_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        self._bs_panes = (left, right)
        self.bs_paned.add(left, stretch="always")
        self.bs_paned.add(right, stretch="always")
        self._bs_stacked = None
        tab.bind("<Configure>", lambda e: self._bs_on_configure(), add="+")

    def _layout_booksmith(self, stacked):
        """Side-by-side on wide windows, list-above-editor on narrow ones."""
        if self._bs_stacked == stacked:
            return
        self._bs_stacked = stacked
        self.bs_paned.configure(orient="vertical" if stacked else "horizontal",
                                sashcursor="sb_v_double_arrow" if stacked else "sb_h_double_arrow")
        self._bs_resize_minsizes()
        self._bs_sash_done = False
        self.after_idle(self._bs_place_sash)

    def _bs_on_configure(self):
        self._bs_resize_minsizes()
        if not getattr(self, "_bs_sash_done", False):
            self._bs_place_sash()

    def _bs_resize_minsizes(self):
        if self._bs_stacked is None:
            return
        s = T.ui_scale(self)
        left, right = self._bs_panes
        if self._bs_stacked:
            self.bs_paned.paneconfigure(left, minsize=int(140 * s))
            self.bs_paned.paneconfigure(right, minsize=int(120 * s))
        else:
            self.bs_paned.paneconfigure(left, minsize=int(300 * s))
            self.bs_paned.paneconfigure(right, minsize=int(260 * s))

    def _bs_place_sash(self):
        """Put the divider at ~55%. Deferred until the tab is actually shown
        (a hidden tab has no size yet)."""
        self.bs_paned.update_idletasks()
        size = self.bs_paned.winfo_height() if self._bs_stacked else self.bs_paned.winfo_width()
        if size < 100:
            return
        if self._bs_stacked:
            self.bs_paned.sash_place(0, 0, int(size * 0.55))
        else:
            self.bs_paned.sash_place(0, int(size * 0.55), 0)
        self._bs_sash_done = True

    # ------------------------------------------------------------------
    # Studio
    # ------------------------------------------------------------------

    def _setup_studio_tab(self):
        self.tab_studio.grid_columnconfigure(0, weight=1)
        self.tab_studio.grid_rowconfigure(0, weight=1)
        self.studio_scroll = T.SmoothScrollableFrame(self.tab_studio)
        self.studio_scroll.grid(row=0, column=0, sticky="nsew")
        self.studio_scroll.grid_columnconfigure((0, 1), weight=1, uniform="studio")
        self.content_frame = self.studio_scroll

        # Voice
        vcard, vbody = T.card(self.studio_scroll, "1  ·  Narrator voice")
        vcard.grid(row=0, column=0, sticky="nsew", padx=(6, 5), pady=(6, 10))
        self.studio_status = ctk.CTkLabel(vbody, text="●  No master voice loaded", text_color=T.DANGER,
                                          font=T.font(13, "bold"), anchor="w")
        self.studio_status.grid(row=0, column=0, sticky="w")
        self.load_voice_btn = T.button(vbody, "Load Voice File (.wav/.mp3)...", self._load_master_voice_direct, kind="neutral")
        self.load_voice_btn.grid(row=1, column=0, sticky="w", pady=(12, 6))
        self.studio_smart_import_var = ctk.BooleanVar(value=True)
        self.studio_smart_import_checkbox = ctk.CTkCheckBox(vbody, text="Smart Import (auto-select the best clip)",
                                                            variable=self.studio_smart_import_var, font=T.font(12))
        self.studio_smart_import_checkbox.grid(row=2, column=0, sticky="w")

        # Book
        bcard, bbody = T.card(self.studio_scroll, "2  ·  Book")
        bcard.grid(row=0, column=1, sticky="nsew", padx=(5, 6), pady=(6, 10))
        self.book_label = ctk.CTkLabel(bbody, text="No book loaded", font=T.font(13, "bold"), anchor="w")
        self.book_label.grid(row=0, column=0, sticky="w")
        self.book_info_label = ctk.CTkLabel(bbody, text="Use BookSmith for EPUB/PDF, or load a .txt / .json manifest.",
                                            text_color=T.TEXT_MUTED, font=T.font(12), anchor="w", wraplength=380, justify="left")
        self.book_info_label.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.load_book_btn = T.button(bbody, "Load Book (.txt/.json)...", self._load_book, kind="neutral")
        self.load_book_btn.grid(row=2, column=0, sticky="w", pady=(12, 0))

        # Background music
        mcard, mbody = T.card(self.studio_scroll, "3  ·  Background music  (optional)")
        mcard.grid(row=1, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 10))
        self.bg_music_header_frame = ctk.CTkFrame(mbody, fg_color="transparent")
        self.bg_music_header_frame.pack(fill="x")
        self.bg_music_enabled_var = ctk.BooleanVar(value=self.bg_music_enabled)
        self.bg_music_checkbox = ctk.CTkCheckBox(self.bg_music_header_frame, text="Mix background music under the narration",
                                                 variable=self.bg_music_enabled_var, font=T.font(13),
                                                 command=self._toggle_bg_music_ui)
        self.bg_music_checkbox.pack(side="left")
        self.bg_music_frame = ctk.CTkFrame(mbody, fg_color=T.SURFACE_2, corner_radius=8)
        mode_row = ctk.CTkFrame(self.bg_music_frame, fg_color="transparent")
        mode_row.pack(fill="x", padx=15, pady=(12, 5))
        self.bg_music_mode_var = ctk.StringVar(value=self.bg_music_mode)
        ctk.CTkLabel(mode_row, text="Mode:", font=T.font(12)).pack(side="left", padx=(0, 10))
        self.bg_simple_radio = ctk.CTkRadioButton(mode_row, text="Cycle through tracks", variable=self.bg_music_mode_var,
                                                  value="simple", command=self._update_bg_music_mode, font=T.font(12))
        self.bg_simple_radio.pack(side="left", padx=5)
        self.bg_perchapter_radio = ctk.CTkRadioButton(mode_row, text="Choose per chapter (in BookSmith)",
                                                      variable=self.bg_music_mode_var, value="per_chapter",
                                                      command=self._update_bg_music_mode, font=T.font(12))
        self.bg_perchapter_radio.pack(side="left", padx=5)
        self.bg_mode_info = T.hint(self.bg_music_frame, "Tracks play in order across chapters (or randomly if checked).")
        self.bg_mode_info.pack(fill="x", padx=15, pady=(0, 5))
        self.bg_random_var = ctk.BooleanVar(value=False)
        self.bg_random_checkbox = ctk.CTkCheckBox(self.bg_music_frame, text="Random order (no immediate repeats)",
                                                  variable=self.bg_random_var, font=T.font(12))
        self.bg_random_checkbox.pack(anchor="w", padx=15, pady=(0, 5))
        self.bg_tracks_frame = ctk.CTkFrame(self.bg_music_frame, fg_color="transparent")
        self.bg_tracks_frame.pack(fill="x", padx=15, pady=5)
        self.bg_add_tracks_btn = T.button(self.bg_tracks_frame, "+ Add Music Files", self._add_bg_music_tracks,
                                          kind="neutral", width=150, height=32)
        self.bg_add_tracks_btn.pack(side="left")
        self.bg_tracks_label = ctk.CTkLabel(self.bg_tracks_frame, text="No music files loaded", font=T.font(12),
                                            text_color=T.TEXT_MUTED)
        self.bg_tracks_label.pack(side="left", padx=10)
        self.bg_track_list_frame = ctk.CTkFrame(self.bg_music_frame, fg_color="transparent")
        self.bg_track_list_frame.pack(fill="x", padx=25, pady=5)
        vol_row = ctk.CTkFrame(self.bg_music_frame, fg_color="transparent")
        vol_row.pack(fill="x", padx=15, pady=5)
        ctk.CTkLabel(vol_row, text="Volume", font=T.font(12), width=80, anchor="w").pack(side="left")
        self.bg_volume_var = ctk.DoubleVar(value=abs(self.bg_music_volume_db))
        self.bg_volume_slider = ctk.CTkSlider(vol_row, from_=10, to=40, number_of_steps=30,
                                              variable=self.bg_volume_var, command=self._update_bg_volume_label)
        self.bg_volume_slider.pack(side="left", fill="x", expand=True, padx=5)
        self.bg_volume_label = ctk.CTkLabel(vol_row, text=f"-{self.bg_volume_var.get():.0f} dB", font=T.font(12), width=60)
        self.bg_volume_label.pack(side="left", padx=5)
        fade_row = ctk.CTkFrame(self.bg_music_frame, fg_color="transparent")
        fade_row.pack(fill="x", padx=15, pady=(5, 12))
        ctk.CTkLabel(fade_row, text="Crossfade", font=T.font(12), width=80, anchor="w").pack(side="left")
        self.bg_fade_var = ctk.DoubleVar(value=self.bg_music_fade_ms / 1000)
        self.bg_fade_slider = ctk.CTkSlider(fade_row, from_=0.5, to=10.0, number_of_steps=19,
                                            variable=self.bg_fade_var, command=self._update_bg_fade_label)
        self.bg_fade_slider.pack(side="left", fill="x", expand=True, padx=5)
        self.bg_fade_label = ctk.CTkLabel(fade_row, text=f"{self.bg_fade_var.get():.1f}s", font=T.font(12), width=60)
        self.bg_fade_label.pack(side="left", padx=5)
        if self.bg_music_tracks:
            self._refresh_bg_track_list()
        if self.bg_music_enabled:
            self.bg_music_frame.pack(fill="x", pady=(12, 0))

        # Render
        rcard, rbody = T.card(self.studio_scroll, "4  ·  Render")
        rcard.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 10))
        rrow = ctk.CTkFrame(rbody, fg_color="transparent")
        rrow.grid(row=0, column=0, sticky="ew")
        rrow.grid_columnconfigure(1, weight=1)
        self.render_btn = T.button(rrow, "Render Audiobook", self._render_book, state="disabled",
                                   width=220, height=46, font=T.font(15, "bold"))
        self.render_btn.grid(row=0, column=0, rowspan=2, padx=(0, 16))
        self.progress_bar = ctk.CTkProgressBar(rrow, height=12, progress_color=T.ACCENT, fg_color=T.SURFACE_2)
        self.progress_bar.grid(row=0, column=1, sticky="ew", pady=(8, 4))
        self.progress_bar.set(0)
        self.progress_label = ctk.CTkLabel(rrow, text="Ready when a voice and a book are loaded.", font=T.font(12),
                                           text_color=T.TEXT_MUTED, anchor="w")
        self.progress_label.grid(row=1, column=1, sticky="w")
        self.open_output_btn = T.button(rrow, "Open Output Folder", self._open_output_folder, kind="neutral", width=170)
        self.open_output_btn.grid(row=0, column=2, rowspan=2, padx=(16, 0))
        T.hint(rbody, "Stopped or interrupted renders resume where they left off - just render the same book again.").grid(
            row=1, column=0, sticky="w", pady=(10, 0))
        self._studio_cards = (vcard, bcard, mcard, rcard)

    def _set_voice_status(self, loaded, name=None):
        if loaded:
            self.studio_status.configure(text=f"●  {name or 'Master voice'} loaded", text_color=T.SUCCESS)
        else:
            self.studio_status.configure(text="●  No master voice loaded", text_color=T.DANGER)

    def _setup_advanced_tab(self):
        """Setup the Advanced Settings tab with performance tuning options."""
        self.tab_advanced.grid_columnconfigure(0, weight=1)
        self.tab_advanced.grid_rowconfigure(0, weight=1)

        # Main scrollable frame
        self.advanced_scroll = T.SmoothScrollableFrame(self.tab_advanced)
        self.advanced_scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=(0, 4))
        self.advanced_scroll.grid_columnconfigure(0, weight=1)

        # Header
        top = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        top.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(top, text="⚙️ ADVANCED SETTINGS",
                             font=(T.FONT_FAMILY, 20, "bold"))
        header.grid(row=0, column=0, pady=(0, 20), sticky="w")

        # Language
        lang_label = ctk.CTkLabel(top, text="🌐 Language (Default: English)",
                                  font=(T.FONT_FAMILY, 16, "bold"))
        lang_label.grid(row=1, column=0, pady=(0, 5), sticky="w")

        from backend import COMMON_LANGUAGES
        self.language_var = ctk.StringVar(value=self.settings.get("language", "English"))
        self.language_combo = ctk.CTkComboBox(top, values=COMMON_LANGUAGES, variable=self.language_var, width=260)
        self.language_combo.grid(row=2, column=0, sticky="w", pady=5)

        lang_info = ctk.CTkLabel(top,
            text="ℹ️ Language of the book text. OmniVoice supports 600+ languages:\n" +
                 "   • Pick one from the list, or type any other language name or ISO code (e.g. 'Swahili', 'sw')\n" +
                 "   • Setting the language explicitly gives better pronunciation than Auto-detect\n" +
                 "   • English-only text clean-up ($, %, &) is applied only when the language is English",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        lang_info.grid(row=3, column=0, sticky="w", pady=5)

        # Quality check
        self.quality_check_var = ctk.BooleanVar(value=self.settings.get("quality_check", True))
        qc_box = ctk.CTkCheckBox(top, text="Quality check: automatically re-render garbled chunks (Recommended)",
                                 variable=self.quality_check_var, font=(T.FONT_FAMILY, 13, "bold"))
        qc_box.grid(row=4, column=0, sticky="w", pady=(15, 5))
        qc_info = ctk.CTkLabel(top,
            text="ℹ️ Each chunk is checked with Whisper (wrong/missing words) and for odd speaking speed.\n" +
                 "   Bad chunks are re-rendered up to 2 more times. Adds roughly 10-20% to render time.\n" +
                 "   Word checks run for the ~100 languages Whisper knows; others get the speed check only.",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        qc_info.grid(row=5, column=0, sticky="w", pady=5)

        sep0 = ctk.CTkFrame(top, height=2, fg_color="gray30")
        sep0.grid(row=6, column=0, sticky="ew", pady=15)

        self._setup_pronunciation_section(top, row=7)

        sep_p = ctk.CTkFrame(top, height=2, fg_color="gray30")
        sep_p.grid(row=10, column=0, sticky="ew", pady=15)

        # Performance Tuning Section
        perf_label = ctk.CTkLabel(self.advanced_scroll, text="🔧 Performance Tuning",
                                 font=(T.FONT_FAMILY, 16, "bold"))
        perf_label.grid(row=1, column=0, pady=(10, 10), sticky="w")

        # Batch Size
        batch_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        batch_frame.grid(row=2, column=0, sticky="ew", pady=10)
        batch_frame.grid_columnconfigure(0, weight=1)

        batch_label = ctk.CTkLabel(batch_frame, text="Batch Size (Default: 2)",
                                   font=(T.FONT_FAMILY, 14, "bold"))
        batch_label.grid(row=0, column=0, sticky="w", pady=5)

        self.batch_size_var = ctk.IntVar(value=self.settings.get("batch_size", 2))
        self.batch_slider = ctk.CTkSlider(batch_frame, from_=1, to=16, number_of_steps=15,
                                         variable=self.batch_size_var, command=self._update_batch_label)
        self.batch_slider.grid(row=1, column=0, sticky="ew", pady=5)

        self.batch_value_label = ctk.CTkLabel(batch_frame, text=f"Current: {self.batch_size_var.get()}",
                                             font=(T.FONT_FAMILY, 12))
        self.batch_value_label.grid(row=2, column=0, sticky="w")

        batch_info = ctk.CTkLabel(batch_frame,
            text="ℹ️ Number of text chunks processed at once on your GPU.\n" +
                 "   • Bigger is NOT faster with OmniVoice: each 400-char chunk already keeps the GPU busy,\n" +
                 "     and big batches add padding and memory pressure. Measured on an RTX 4070 Ti:\n" +
                 "     batch 1-2 = 11x real-time, batch 4 = 9x, batch 10 = 8x\n" +
                 "   • Recommended: 2 (try 4 on 24 GB cards)\n" +
                 "   • If 'VRAM free' in the Activity Log drops below ~1 GB, lower the batch size",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        batch_info.grid(row=3, column=0, sticky="w", pady=5)

        self.auto_detect_btn = ctk.CTkButton(batch_frame, text="Auto-Detect Optimal Size",
                                            command=self._auto_detect_batch_size,
                                            fg_color="#555555", width=200)
        self.auto_detect_btn.grid(row=4, column=0, sticky="w", pady=5)

        # Separator
        sep1 = ctk.CTkFrame(self.advanced_scroll, height=2, fg_color="gray30")
        sep1.grid(row=3, column=0, sticky="ew", pady=15)

        # Chunk Size
        chunk_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        chunk_frame.grid(row=4, column=0, sticky="ew", pady=10)
        chunk_frame.grid_columnconfigure(0, weight=1)

        chunk_label = ctk.CTkLabel(chunk_frame, text="Chunk Size (Default: 400 chars)",
                                   font=(T.FONT_FAMILY, 14, "bold"))
        chunk_label.grid(row=0, column=0, sticky="w", pady=5)

        self.chunk_size_var = ctk.IntVar(value=self.settings.get("chunk_size", 400))
        self.chunk_slider = ctk.CTkSlider(chunk_frame, from_=150, to=450, number_of_steps=30,
                                         variable=self.chunk_size_var, command=self._update_chunk_label)
        self.chunk_slider.grid(row=1, column=0, sticky="ew", pady=5)

        self.chunk_value_label = ctk.CTkLabel(chunk_frame, text=f"Current: {self.chunk_size_var.get()} characters",
                                             font=(T.FONT_FAMILY, 12))
        self.chunk_value_label.grid(row=2, column=0, sticky="w")

        chunk_info = ctk.CTkLabel(chunk_frame,
            text="ℹ️ Maximum text length per segment.\n" +
                 "   • Larger = more context per chunk, fewer seams, faster overall\n" +
                 "   • Smaller = lower VRAM per chunk\n" +
                 "   • Capped at 450 so each chunk stays under OmniVoice's internal\n" +
                 "     30-second re-split threshold (avoids audible seams)\n" +
                 "   • Chunks break at sentence boundaries and prefer paragraph ends",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        chunk_info.grid(row=3, column=0, sticky="w", pady=5)

        # Separator
        sep2 = ctk.CTkFrame(self.advanced_scroll, height=2, fg_color="gray30")
        sep2.grid(row=5, column=0, sticky="ew", pady=15)

        # Quality & Performance Section
        quality_label = ctk.CTkLabel(self.advanced_scroll, text="🎛️ Generation Quality",
                                     font=(T.FONT_FAMILY, 16, "bold"))
        quality_label.grid(row=6, column=0, pady=(10, 10), sticky="w")

        # Guidance Scale
        gs_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        gs_frame.grid(row=7, column=0, sticky="ew", pady=10)
        gs_frame.grid_columnconfigure(0, weight=1)

        gs_label = ctk.CTkLabel(gs_frame, text="Guidance Scale (Default: 2.0)",
                                font=(T.FONT_FAMILY, 14, "bold"))
        gs_label.grid(row=0, column=0, sticky="w", pady=5)

        self.guidance_scale_var = ctk.DoubleVar(value=self.settings.get("guidance_scale", 2.0))
        self.gs_slider = ctk.CTkSlider(gs_frame, from_=1.0, to=4.0, number_of_steps=30,
                                       variable=self.guidance_scale_var, command=self._update_gs_label)
        self.gs_slider.grid(row=1, column=0, sticky="ew", pady=5)

        self.gs_value_label = ctk.CTkLabel(gs_frame, text=f"Current: {self.guidance_scale_var.get():.1f}",
                                           font=(T.FONT_FAMILY, 12))
        self.gs_value_label.grid(row=2, column=0, sticky="w")

        gs_info = ctk.CTkLabel(gs_frame,
            text="ℹ️ How closely generation follows the reference/instruction:\n" +
                 "   • 1.0-1.5 = Low guidance (more variation from reference)\n" +
                 "   • 2.0 = Default (good balance)\n" +
                 "   • 3.0-4.0 = High guidance (closer to reference, less creative)",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        gs_info.grid(row=3, column=0, sticky="w", pady=5)

        # Num Diffusion Steps
        step_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        step_frame.grid(row=8, column=0, sticky="ew", pady=10)
        step_frame.grid_columnconfigure(0, weight=1)

        step_label = ctk.CTkLabel(step_frame, text="Diffusion Steps (Default: 32)",
                                  font=(T.FONT_FAMILY, 14, "bold"))
        step_label.grid(row=0, column=0, sticky="w", pady=5)

        self.num_step_var = ctk.IntVar(value=self.settings.get("num_step", 32))
        self.step_slider = ctk.CTkSlider(step_frame, from_=8, to=64, number_of_steps=56,
                                        variable=self.num_step_var, command=self._update_step_label)
        self.step_slider.grid(row=1, column=0, sticky="ew", pady=5)

        self.step_value_label = ctk.CTkLabel(step_frame, text=f"Current: {self.num_step_var.get()}",
                                            font=(T.FONT_FAMILY, 12))
        self.step_value_label.grid(row=2, column=0, sticky="w")

        step_info = ctk.CTkLabel(step_frame,
            text="ℹ️ Number of iterative refinement steps (speed vs quality):\n" +
                 "   • 16 = ~2x faster than 32 | 24 = ~1.3x faster (word accuracy unchanged in tests)\n" +
                 "   • 32 = Default (best quality; render time scales with steps)\n" +
                 "   • 48-64 = Slower, rarely audibly better",
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        step_info.grid(row=3, column=0, sticky="w", pady=5)

        # Speaking Speed
        speed_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        speed_frame.grid(row=9, column=0, sticky="ew", pady=10)
        speed_frame.grid_columnconfigure(0, weight=1)

        speed_label = ctk.CTkLabel(speed_frame, text="Speaking Speed (Default: 1.0)",
                                   font=(T.FONT_FAMILY, 14, "bold"))
        speed_label.grid(row=0, column=0, sticky="w", pady=5)

        self.speed_var = ctk.DoubleVar(value=self.settings.get("speed", 1.0))
        self.speed_slider = ctk.CTkSlider(speed_frame, from_=0.5, to=2.0, number_of_steps=30,
                                         variable=self.speed_var, command=self._update_speed_label)
        self.speed_slider.grid(row=1, column=0, sticky="ew", pady=5)

        self.speed_value_label = ctk.CTkLabel(speed_frame, text=f"Current: {self.speed_var.get():.2f}x",
                                             font=(T.FONT_FAMILY, 12))
        self.speed_value_label.grid(row=2, column=0, sticky="w")

        speed_info = ctk.CTkLabel(speed_frame,
            text=("ℹ️ Speaking rate multiplier:\n"
                   "   • 0.50 = Half speed (slower, more deliberate)\n"
                   "   • 1.00 = Normal speed (default)\n"
                   "   • 1.50 = 50% faster\n"
                   "   • 2.00 = Double speed"),
            font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        speed_info.grid(row=3, column=0, sticky="w", pady=5)

        # Separator
        sep3 = ctk.CTkFrame(self.advanced_scroll, height=2, fg_color="gray30")
        sep3.grid(row=10, column=0, sticky="ew", pady=15)

        # Monitoring Section
        monitor_label = ctk.CTkLabel(self.advanced_scroll, text="📊 Monitoring & Logging",
                                     font=(T.FONT_FAMILY, 16, "bold"))
        monitor_label.grid(row=11, column=0, pady=(10, 10), sticky="w")

        monitor_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        monitor_frame.grid(row=12, column=0, sticky="ew", pady=10)

        self.show_vram_var = ctk.BooleanVar(value=self.settings.get("show_vram", True))
        self.vram_checkbox = ctk.CTkCheckBox(monitor_frame, text="Show VRAM usage in Activity Log",
                                            variable=self.show_vram_var)
        self.vram_checkbox.grid(row=0, column=0, sticky="w", pady=5)

        self.show_timing_var = ctk.BooleanVar(value=self.settings.get("show_timing", True))
        self.timing_checkbox = ctk.CTkCheckBox(monitor_frame, text="Show per-chunk timing information",
                                              variable=self.show_timing_var)
        self.timing_checkbox.grid(row=1, column=0, sticky="w", pady=5)

        self.debug_mode_var = ctk.BooleanVar(value=self.settings.get("debug_mode", False))
        self.debug_checkbox = ctk.CTkCheckBox(monitor_frame, text="Enable verbose debug logging",
                                             variable=self.debug_mode_var)
        self.debug_checkbox.grid(row=2, column=0, sticky="w", pady=5)

        # Separator
        sep4 = ctk.CTkFrame(self.advanced_scroll, height=2, fg_color="gray30")
        sep4.grid(row=13, column=0, sticky="ew", pady=15)

        # Quick Tips Section
        tips_label = ctk.CTkLabel(self.advanced_scroll, text="💡 Quick Tips",
                                 font=(T.FONT_FAMILY, 16, "bold"))
        tips_label.grid(row=14, column=0, pady=(10, 10), sticky="w")

        tips_text = (
            "• Start with defaults if unsure\n"
            "• Biggest speed win: a short (5-10 s) voice clip. Every chunk re-reads the\n"
            "  reference, so a 7 s clip renders ~1.5x faster than a 15 s one\n"
            "• Next: Diffusion Steps (render time scales with them), then Batch Size 1-2\n"
            "• Close other GPU-heavy programs while rendering: on Windows a full GPU\n"
            "  silently spills into system RAM and becomes several times slower\n"
            "• Stopped or crashed renders resume automatically - just render the same book again"
        )
        tips_display = ctk.CTkLabel(self.advanced_scroll, text=tips_text,
                                    font=(T.FONT_FAMILY, 11), justify="left", text_color=T.TEXT_MUTED)
        tips_display.grid(row=15, column=0, sticky="w", pady=5)

        # Bottom buttons
        button_frame = ctk.CTkFrame(self.advanced_scroll, fg_color="transparent")
        button_frame.grid(row=16, column=0, sticky="ew", pady=20)
        button_frame.grid_columnconfigure(1, weight=1)

        reset_btn = ctk.CTkButton(button_frame, text="Reset to Defaults",
                                 command=self._reset_advanced_settings,
                                 fg_color="#cc5555", hover_color="#aa4444", width=150)
        reset_btn.grid(row=0, column=0, padx=5)

        apply_btn = ctk.CTkButton(button_frame, text="Apply Settings",
                                 command=self._apply_advanced_settings,
                                 fg_color="#55cc55", hover_color="#44aa44", width=150)
        apply_btn.grid(row=0, column=2, padx=5)

    # ------------------------------------------------------------------
    # Pronunciation dictionary
    # ------------------------------------------------------------------

    def _setup_pronunciation_section(self, parent, row):
        ctk.CTkLabel(parent, text="🗣️ Pronunciation Dictionary", font=T.font(16, "bold")).grid(
            row=row, column=0, sticky="w", pady=(0, 5))
        T.hint(parent,
               "Fix names and words the narrator says wrong. Changes apply to every render (only affected chunks re-render).\n"
               "   • Phonemes in brackets are the most reliable (English): Acheson → [AE1 CH AH0 S AH0 N]\n"
               "     Vowels need a stress digit (1 = stressed, 0 = unstressed). Look words up at cmudict / "
               "an online ARPAbet converter.\n"
               "   • Or type a 'sounds like' spelling (any language): Brzezinski → Bruh zhin skee\n"
               "   • Always press ▶ Test to hear it in your narrator's voice. Matching ignores case and covers "
               "possessives (Acheson's).",
               wraplength=900).grid(row=row + 1, column=0, sticky="w", pady=(0, 8))

        box = ctk.CTkFrame(parent, fg_color=T.SURFACE, corner_radius=T.RADIUS, border_width=1, border_color=T.BORDER)
        box.grid(row=row + 2, column=0, sticky="ew")
        box.grid_columnconfigure(1, weight=1)
        form = ctk.CTkFrame(box, fg_color="transparent")
        form.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(12, 6))
        form.grid_columnconfigure(1, weight=1)
        self.pron_word = ctk.CTkEntry(form, placeholder_text="Word or name (e.g. Acheson)", width=210,
                                      font=T.font(13), fg_color=T.SURFACE_2)
        self.pron_word.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self.pron_value = ctk.CTkEntry(form, placeholder_text="[AE1 CH AH0 S AH0 N]  or  sounds-like spelling",
                                       font=T.font(13), fg_color=T.SURFACE_2)
        self.pron_value.grid(row=0, column=1, padx=(0, 8), sticky="ew")
        self.pron_test_btn = T.button(form, "▶ Test", self._test_pronunciation, kind="neutral", width=80)
        self.pron_test_btn.grid(row=0, column=2, padx=(0, 6))
        T.button(form, "Save", self._save_pronunciation, kind="success", width=70).grid(row=0, column=3, padx=(0, 6))
        T.button(form, "Remove", self._remove_pronunciation, kind="danger", width=80).grid(row=0, column=4)

        T.style_treeview(self)
        s = T.ui_scale(self)
        self.pron_tree = ttk.Treeview(box, columns=("word", "pron"), show="headings", style="Vox.Treeview",
                                      selectmode="browse", height=6)
        self.pron_tree.heading("word", text="Word", anchor="w")
        self.pron_tree.heading("pron", text="Say it as", anchor="w")
        self.pron_tree.column("word", width=int(200 * s), stretch=False)
        self.pron_tree.column("pron", width=int(400 * s), stretch=True)
        self.pron_tree.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        self.pron_tree.bind("<<TreeviewSelect>>", self._on_pron_select)
        self._refresh_pron_table()

    def _refresh_pron_table(self):
        t = self.pron_tree
        t.delete(*t.get_children())
        for word, pron in sorted(self.settings.get("pronunciations", {}).items(), key=lambda kv: kv[0].lower()):
            t.insert("", "end", iid=word, values=(word, pron))

    def _on_pron_select(self, _event=None):
        sel = self.pron_tree.selection()
        if not sel:
            return
        word = sel[0]
        self.pron_word.delete(0, "end"); self.pron_word.insert(0, word)
        self.pron_value.delete(0, "end"); self.pron_value.insert(0, self.settings["pronunciations"].get(word, ""))

    def _read_pron_form(self):
        from backend import normalize_pronunciation
        word = " ".join(self.pron_word.get().split())
        if not word:
            raise ValueError("Enter the word or name to fix.")
        return word, normalize_pronunciation(self.pron_value.get())

    def _push_pronunciations(self):
        if self.engine:
            self.engine.set_pronunciations(self.settings.get("pronunciations", {}))

    def _save_pronunciation(self):
        try:
            word, pron = self._read_pron_form()
        except ValueError as e:
            messagebox.showerror("Pronunciation", str(e))
            return
        prons = self.settings.setdefault("pronunciations", {})
        for existing in list(prons):  # replace case-insensitively
            if existing.lower() == word.lower():
                del prons[existing]
        prons[word] = pron
        self._save_settings()
        self._push_pronunciations()
        self._refresh_pron_table()
        self.log(f"Pronunciation saved: {word} → {pron}")

    def _remove_pronunciation(self):
        word = " ".join(self.pron_word.get().split())
        prons = self.settings.get("pronunciations", {})
        match = next((w for w in prons if w.lower() == word.lower()), None)
        if not match:
            return
        del prons[match]
        self._save_settings()
        self._push_pronunciations()
        self._refresh_pron_table()
        self.pron_word.delete(0, "end"); self.pron_value.delete(0, "end")
        self.log(f"Pronunciation removed: {match}")

    def _test_pronunciation(self):
        if not self.engine:
            messagebox.showinfo("Pronunciation", "The engine is still loading.")
            return
        try:
            word, pron = self._read_pron_form()
        except ValueError as e:
            messagebox.showerror("Pronunciation", str(e))
            return
        self.pron_test_btn.configure(state="disabled", text="...")
        voice = self.master_voice_path

        def run():
            try:
                path = self.engine.preview_pronunciation(word, pron, voice_path=voice)
                self.ui(lambda: os.startfile(path))
            except Exception as e:
                self.log(traceback.format_exc())
                self.ui(lambda m=str(e): messagebox.showerror("Pronunciation", m))
            finally:
                self.ui(lambda: self.pron_test_btn.configure(state="normal", text="▶ Test"))
        threading.Thread(target=run, daemon=True).start()

    def _update_batch_label(self, value):
        """Update the batch size label when slider moves."""
        self.batch_value_label.configure(text=f"Current: {int(float(value))}")

    def _update_chunk_label(self, value):
        """Update the chunk size label when slider moves."""
        self.chunk_value_label.configure(text=f"Current: {int(float(value))} characters")

    def _update_gs_label(self, value):
        self.gs_value_label.configure(text=f"Current: {float(value):.1f}")

    def _update_step_label(self, value):
        self.step_value_label.configure(text=f"Current: {int(float(value))}")

    def _update_speed_label(self, value):
        self.speed_value_label.configure(text=f"Current: {float(value):.2f}x")

    def _auto_detect_batch_size(self):
        """Auto-detect optimal batch size based on available VRAM."""
        try:
            import torch
            if torch.cuda.is_available():
                total_vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
                free_gb = torch.cuda.mem_get_info()[0] / (1024**3)
                if self.engine is not None:
                    # Memory this app already holds can be reused by batches.
                    free_gb += (torch.cuda.memory_reserved() - torch.cuda.memory_allocated()) / (1024**3)
                else:
                    free_gb -= 3.5  # model not loaded yet

                # Small batches are fastest with OmniVoice (measured: batch 1-2
                # beats 4 and 10). Go to 4 only with lots of free memory, and
                # drop to 1 when memory is tight: Windows does not raise
                # out-of-memory when the GPU fills up - it spills into system
                # RAM and gets several times slower.
                suggested = 4 if free_gb >= 14 else (2 if free_gb >= 3 else 1)

                self.batch_size_var.set(suggested)
                self._update_batch_label(suggested)

                messagebox.showinfo("Auto-Detect",
                    f"GPU memory: {total_vram_gb:.1f} GB total, ~{max(free_gb, 0):.1f} GB available\n" +
                    f"Suggested batch size: {suggested}\n\n" +
                    "Close other GPU-heavy programs (games, browsers with video,\n" +
                    "other AI tools) and run Auto-Detect again for a larger batch.")
            else:
                messagebox.showwarning("Auto-Detect", "No CUDA GPU detected!")
        except Exception as e:
            messagebox.showerror("Auto-Detect Error", f"Failed to detect GPU: {str(e)}")

    def _reset_advanced_settings(self):
        """Reset all advanced settings to defaults."""
        d = self._default_settings()
        self.language_var.set(d["language"])
        self.quality_check_var.set(d["quality_check"])
        self.batch_size_var.set(d["batch_size"])
        self.chunk_size_var.set(d["chunk_size"])
        self.guidance_scale_var.set(d["guidance_scale"])
        self.num_step_var.set(d["num_step"])
        self.speed_var.set(d["speed"])
        self.show_vram_var.set(True)
        self.show_timing_var.set(True)
        self.debug_mode_var.set(False)
        self._update_batch_label(d["batch_size"])
        self._update_chunk_label(d["chunk_size"])
        self._update_gs_label(d["guidance_scale"])
        self._update_step_label(d["num_step"])
        self._update_speed_label(d["speed"])
        messagebox.showinfo("Reset", "Advanced settings reset to defaults!")

    def _apply_advanced_settings(self):
        """Apply and save advanced settings without reloading the model."""
        from backend import resolve_language
        try:
            lang_display, _ = resolve_language(self.language_var.get())
        except ValueError as e:
            messagebox.showerror("Unknown Language", str(e))
            return
        self.language_var.set(lang_display)
        self._save_settings()

        # Update engine parameters in-place (no model reload needed)
        if self.engine:
            self.engine.set_language(lang_display)
            self.engine.quality_check = bool(self.quality_check_var.get())
            self.engine.batch_size = int(self.batch_size_var.get())
            self.engine.chunk_size = int(self.chunk_size_var.get())
            self.engine.guidance_scale = float(self.guidance_scale_var.get())
            self.engine.num_step = int(self.num_step_var.get())
            self.engine.speed = float(self.speed_var.get())

        msg = (f"Advanced settings applied!\n\n" +
            f"Language: {lang_display}\n" +
            f"Quality Check: {'On' if self.quality_check_var.get() else 'Off'}\n" +
            f"Batch Size: {self.batch_size_var.get()}\n" +
            f"Chunk Size: {self.chunk_size_var.get()}\n" +
            f"Guidance Scale: {self.guidance_scale_var.get():.1f}\n" +
            f"Diffusion Steps: {self.num_step_var.get()}\n" +
            f"Speed: {self.speed_var.get():.2f}x")
        self.log("Settings applied: " + msg.replace('\n', ' | '))
        messagebox.showinfo("Settings Applied", msg)

    def _start_engine_thread(self):
        def load():
            try:
                self.engine = None
                s = self.settings
                self.engine = AudioEngine(
                    log_callback=self.log,
                    batch_size=s.get("batch_size", 2),
                    chunk_size=s.get("chunk_size", 400),
                    guidance_scale=s.get("guidance_scale", 2.0),
                    num_step=s.get("num_step", 32),
                    speed=s.get("speed", 1.0),
                    language=s.get("language", "English"),
                    quality_check=s.get("quality_check", True),
                )
                try:
                    self.engine.set_pronunciations(s.get("pronunciations", {}))
                    if s.get("pronunciations"):
                        self.log(f"Pronunciation dictionary: {len(s['pronunciations'])} entr"
                                 f"{'y' if len(s['pronunciations']) == 1 else 'ies'} loaded")
                except ValueError as e:
                    self.log(f"Pronunciation dictionary has an invalid entry and was skipped: {e}")
                self.set_status(f"Ready  ·  OmniVoice  ·  {self.engine.language_name}", "ready")
                self.ui(lambda: self.engine_pill.configure(text="●  Engine ready"))
                self.ui(lambda: self.gen_btn.configure(state="normal"))
                self.ui(self._check_render_ready)
            except Exception as e:
                err_msg = traceback.format_exc()
                self.log("ENGINE ERROR:\n" + err_msg)
                self.set_status("Engine failed to load - see Activity Log", "error")
                self.ui(lambda: self.engine_pill.configure(text="●  Engine error"))

        threading.Thread(target=load, daemon=True).start()


    def _choose_ref_file(self):
        path = filedialog.askopenfilename(filetypes=[("Audio", "*.wav *.mp3")])
        if not path:
            return

        # Smart Import processing
        if self.smart_import_var.get():
            self.log("Smart Import: Processing audio...")
            try:
                from backend import smart_import_audio
                optimized_path, info_msg = smart_import_audio(path, log_callback=self.log)
                self.ref_file_path = optimized_path
                self.log(f"✓ {info_msg}")
            except Exception as e:
                self.log(f"Smart Import failed: {e}, using original file")
                self.ref_file_path = path
        else:
            self.ref_file_path = path

        self.ref_file_path_label.configure(text=os.path.basename(path))

    def _generate_preview(self):
        mode = self.mode_var.get()
        text = self.preview_entry.get()
        self.gen_btn.configure(state="disabled", text="Working...")
        self.status_bar.configure(text="Generating...")
        def run():
            try:
                if mode == "design":
                    desc = self.desc_entry.get("0.0", "end").strip()
                    if not desc:
                        raise ValueError("Please enter voice attributes (e.g. 'male, moderate pitch, british accent')")
                    path = self.engine.create_voice_design(text, desc)
                else:
                    if not hasattr(self, 'ref_file_path'): raise ValueError("No file selected")
                    path = self.engine.create_voice_clone_preview(text, self.ref_file_path)
                self.preview_path = path
                self.ui(lambda: self.play_btn.configure(state="normal"))
                self.ui(lambda: self.save_master_btn.configure(state="normal"))
                self.ui(lambda: self.status_bar.configure(text="Done"))
            except ValueError as e:
                err = str(e)
                self.log(f"Input error: {err}")
                # Check if it's an OmniVoice unsupported instruct error - show helpful message
                if "Unsupported instruct items" in err or "unsupported" in err.lower():
                    valid = ("Valid voice attributes (comma-separated):\n\n"
                             "Gender: male, female\n"
                             "Age: child, teenager, young adult, middle-aged, elderly\n"
                             "Pitch: very low, low, moderate, high, very high\n"
                             "Style: whisper\n"
                             "Accent: american, british, australian, canadian, indian, \n"
                             "        chinese, japanese, korean, portuguese, russian\n\n"
                             "Example: 'female, british accent'")
                    self.ui(lambda: messagebox.showerror("Invalid Voice Attributes", valid))
                else:
                    self.ui(lambda: messagebox.showerror("Error", err))
            except Exception as e:
                self.log(traceback.format_exc())
                self.ui(lambda m=str(e): messagebox.showerror("Error", m))
            finally:
                self.ui(lambda: self.gen_btn.configure(state="normal", text="Generate Preview"))
        threading.Thread(target=run, daemon=True).start()

    def _play_preview(self):
        if self.preview_path: os.startfile(self.preview_path)

    def _save_master(self):
        if self.preview_path:
            import shutil
            target = "master_voice.wav"
            if self.mode_var.get() == "design": shutil.copy(self.preview_path, target)
            else: shutil.copy(self.ref_file_path, target)
            self.master_voice_path = target
            self._set_voice_status(True, os.path.basename(self.master_voice_path))
            self._check_render_ready()
            self.log("Master voice saved.")

    def _load_master_voice_direct(self):
        path = filedialog.askopenfilename(filetypes=[("Audio", "*.wav *.mp3")])
        if not path:
            return

        # Smart Import processing
        if self.studio_smart_import_var.get():
            self.log("Smart Import: Processing master voice...")
            try:
                from backend import smart_import_audio
                optimized_path, info_msg = smart_import_audio(path, log_callback=self.log)
                self.master_voice_path = optimized_path
                self.log(f"✓ {info_msg}")
            except Exception as e:
                self.log(f"Smart Import failed: {e}, using original file")
                self.master_voice_path = path
        else:
            self.master_voice_path = path

        self._set_voice_status(True, os.path.basename(path))
        self._check_render_ready()
        self.log(f"Loaded voice: {os.path.basename(path)}")

    def _load_book(self):
        path = filedialog.askopenfilename(
            filetypes=[
                ("Supported Files", "*.txt *.json"),
                ("Text Files", "*.txt"),
                ("JSON Manifest", "*.json"),
                ("All Files", "*.*")
            ]
        )
        if not path:
            return

        # Clear any previously converted files
        if self.engine:
            self.engine.clear_converted_files()

        self.book_path = path
        file_ext = path.lower().split('.')[-1]
        self.book_is_json = file_ext == 'json'

        # Handle different file types
        if file_ext == 'json':
            # JSON manifest - load and display summary
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    manifest = json.load(f)

                title = manifest.get("title", "Untitled")
                author = manifest.get("author", "Unknown")
                chapter_count = len(manifest.get("chapters", []))

                self.book_metadata = {
                    "title": title,
                    "author": author,
                    "chapter_count": chapter_count
                }

                self.book_label.configure(text=f"📖 {title}")
                self.book_info_label.configure(
                    text=f"by {author} • {chapter_count} chapters • JSON Manifest"
                )
                self.log(f"Loaded JSON manifest: '{title}' by {author} ({chapter_count} chapters)")

            except Exception as e:
                self.log(f"Error reading JSON manifest: {e}")
                messagebox.showerror("JSON Error", f"Failed to read JSON manifest:\n{str(e)}")
                self.book_path = None
                self.book_is_json = False
                return

        else:
            # Regular TXT file
            self.book_metadata = None
            self.book_label.configure(text=os.path.basename(path))
            self.book_info_label.configure(text="")
            self.log(f"Loaded book: {path}")

        self._check_render_ready()

    def _check_render_ready(self):
        # Book is ready if we have book_path OR book_metadata (from BookSmith)
        book_ready = self.book_path or (self.book_metadata and self.book_metadata.get("manifest"))

        if self.master_voice_path and book_ready and self.engine:
            self.render_btn.configure(state="normal")

    # ========== Background Music Handlers ========== #

    def _toggle_bg_music_ui(self):
        """Show/hide background music controls when checkbox is toggled."""
        if self.bg_music_enabled_var.get():
            self.bg_music_frame.pack(fill="x", pady=(12, 0))
            self.bg_music_enabled = True
        else:
            self.bg_music_frame.pack_forget()
            self.bg_music_enabled = False
        if self.booksmith_data:
            self._display_booksmith_chapters(self.booksmith_data)

    def _add_bg_music_tracks(self):
        """Open file dialog to add music tracks."""
        paths = filedialog.askopenfilenames(
            title="Select Background Music Files",
            filetypes=[("Audio Files", "*.mp3 *.wav *.flac *.ogg *.m4a")]
        )
        if not paths:
            return

        for p in paths:
            if p not in self.bg_music_tracks:
                self.bg_music_tracks.append(p)

        self._refresh_bg_track_list()
        self.log(f"Added {len(paths)} background music track(s)")

    def _remove_bg_music_track(self, index):
        """Remove a music track by index."""
        if 0 <= index < len(self.bg_music_tracks):
            removed = os.path.basename(self.bg_music_tracks.pop(index))
            self._refresh_bg_track_list()
            self.log(f"Removed track: {removed}")

    def _refresh_bg_track_list(self):
        """Refresh the track list UI widgets."""
        # Clear old widgets
        for widget in self.bg_track_list_frame.winfo_children():
            widget.destroy()
        self.bg_music_track_widgets = []

        if not self.bg_music_tracks:
            self.bg_tracks_label.configure(text="No music files loaded")
            return

        self.bg_tracks_label.configure(text=f"{len(self.bg_music_tracks)} track(s) loaded")

        for idx, track_path in enumerate(self.bg_music_tracks):
            row = ctk.CTkFrame(self.bg_track_list_frame, fg_color="transparent")
            row.pack(fill="x", pady=1)

            num_label = ctk.CTkLabel(row, text=f"{idx + 1}.", font=(T.FONT_FAMILY, 11), width=25)
            num_label.pack(side="left")

            name_label = ctk.CTkLabel(
                row,
                text=os.path.basename(track_path),
                font=(T.FONT_FAMILY, 11),
                anchor="w"
            )
            name_label.pack(side="left", fill="x", expand=True, padx=5)

            remove_btn = ctk.CTkButton(
                row,
                text="×",
                width=28,
                height=22,
                fg_color="#cc4444",
                hover_color="#aa2222",
                font=(T.FONT_FAMILY, 14, "bold"),
                command=lambda i=idx: self._remove_bg_music_track(i)
            )
            remove_btn.pack(side="right")

            self.bg_music_track_widgets.append((name_label, remove_btn))

        # Refresh BookSmith chapter dropdowns if in per-chapter mode
        if self.bg_music_mode_var.get() == "per_chapter" and self.booksmith_data:
            self._display_booksmith_chapters(self.booksmith_data)

    def _update_bg_music_mode(self):
        """Called when mode radio buttons change."""
        self.bg_music_mode = self.bg_music_mode_var.get()
        if self.bg_music_mode == "per_chapter":
            self.bg_mode_info.configure(
                text="Per-Chapter: assign tracks in BookSmith tab after loading a book. Each chapter gets its own track picker."
            )
        else:
            self.bg_mode_info.configure(
                text="Simple: tracks play in order (or random if checked). Per-Chapter: assign tracks in BookSmith tab."
            )
        # Show/hide random checkbox based on mode
        if self.bg_music_mode == "simple":
            self.bg_random_checkbox.pack(anchor="w", padx=15, pady=(0, 5), after=self.bg_mode_info)
        else:
            self.bg_random_checkbox.pack_forget()
        # Refresh BookSmith chapter dropdowns if book is loaded
        if self.booksmith_data:
            self._display_booksmith_chapters(self.booksmith_data)

    def _update_bg_volume_label(self, value):
        """Update the volume label when slider moves."""
        self.bg_volume_label.configure(text=f"-{float(value):.0f} dB")
        self.bg_music_volume_db = -int(float(value))

    def _update_bg_fade_label(self, value):
        """Update the fade label when slider moves."""
        self.bg_fade_label.configure(text=f"{float(value):.1f}s")
        self.bg_music_fade_ms = int(float(value) * 1000)

    def _update_bg_music_ui_from_state(self):
        """Sync UI widgets with current state (used after loading settings)."""
        self.bg_music_enabled_var.set(self.bg_music_enabled)
        self.bg_music_mode_var.set(self.bg_music_mode)
        self.bg_volume_var.set(abs(self.bg_music_volume_db))
        self.bg_volume_label.configure(text=f"-{abs(self.bg_music_volume_db):.0f} dB")
        self.bg_fade_var.set(self.bg_music_fade_ms / 1000)
        self.bg_fade_label.configure(text=f"{self.bg_music_fade_ms / 1000:.1f}s")
        if hasattr(self, 'bg_random_var'):
            self.bg_random_var.set(self.bg_music_random)
        if self.bg_music_enabled:
            self.bg_music_frame.pack(fill="x", pady=(12, 0))
        self._refresh_bg_track_list()

    def _apply_bg_music_to_engine(self):
        """Push current UI settings to the engine."""
        if not self.engine:
            return
        self.engine.set_background_music(
            enabled=self.bg_music_enabled_var.get(),
            tracks=self.bg_music_tracks,
            mode=self.bg_music_mode_var.get(),
            chapter_map=self.bg_music_chapter_map,
            volume_db=-int(self.bg_volume_var.get()),
            fade_ms=int(self.bg_fade_var.get() * 1000),
            randomize=self.bg_random_var.get(),
        )

    def _render_book(self):
        if self.is_rendering:
            # STOP COMMAND
            self.stop_event.set()
            self.render_btn.configure(text="Stopping...", state="disabled")
            return

        # START COMMAND
        self.stop_event.clear()
        self.is_rendering = True
        self.render_btn.configure(text="■  Stop Render", fg_color=T.DANGER, hover_color=T.DANGER_HOVER)
        
        # Save settings on start
        self._save_settings()

        # Push background music settings to engine
        self._apply_bg_music_to_engine()
        if self.bg_music_enabled_var.get() and self.bg_music_tracks:
            self.log(f"Background music enabled: {self.bg_music_mode_var.get()} mode, {len(self.bg_music_tracks)} track(s)")

        self.set_status("Rendering...", "busy")
        self.progress_bar.set(0)
        self.progress_label.configure(text="Preparing voice and text...")
        self._render_started = time.time()

        def progress(p):
            def _apply():
                self.progress_bar.set(p)
                elapsed = time.time() - self._render_started
                text = f"{p * 100:.0f}%"
                if 0.02 < p < 1:
                    eta = elapsed * (1 - p) / p
                    text += f"  ·  about {int(eta // 60)} min {int(eta % 60):02d} s left"
                self.progress_label.configure(text=text)
            self.ui(_apply)
        
        def run():
            try:
                # Check if we're rendering from JSON manifest or regular TXT
                if self.book_is_json:
                    self.log("Using JSON manifest rendering mode (M4B with chapters)")

                    # Check if we have a processed manifest (EPUB/PDF) or JSON file
                    if self.book_metadata and "manifest" in self.book_metadata:
                        # EPUB/PDF processed to manifest - pass manifest directly
                        out = self.engine.render_from_manifest_dict(
                            self.book_metadata["manifest"],
                            self.master_voice_path,
                            progress_callback=progress,
                            stop_event=self.stop_event,
                            chunk_size=int(self.chunk_size_var.get()) # UPDATED: Pass manual chunk size
                        )
                    else:
                        # JSON file - pass file path
                        out = self.engine.render_from_manifest(
                            self.book_path,
                            self.master_voice_path,
                            progress_callback=progress,
                            stop_event=self.stop_event,
                            chunk_size=int(self.chunk_size_var.get()) # UPDATED: Pass manual chunk size
                        )
                else:
                    self.log("Using standard TXT rendering mode (single MP3)")
                    # NOTE: render_book (txt) doesn't support the override arg yet, relies on engine init
                    out = self.engine.render_book(
                        self.book_path,
                        self.master_voice_path,
                        progress_callback=progress,
                        stop_event=self.stop_event
                    )

                if out:
                    mins = (time.time() - self._render_started) / 60
                    self.ui(lambda: self.progress_label.configure(text=f"Done in {mins:.1f} min  ·  {os.path.basename(out)}"))
                    self.set_status("Done", "ready")
                    self.ui(lambda: messagebox.showinfo("Success", f"Audiobook created!\n\nSaved to:\n{out}"))
                else:
                    self.ui(lambda: self.progress_label.configure(text="Stopped - render again to resume where it left off."))
                    self.set_status("Stopped", "idle")
            except Exception as e:
                self.log(traceback.format_exc())
                self.ui(lambda: self.progress_label.configure(text="Render failed - see Activity Log. Rendering again resumes."))
                self.set_status("Render failed", "error")
                self.ui(lambda: messagebox.showerror("Error", "Render failed. Check Activity Log for details."))
            finally:
                self.is_rendering = False
                self.ui(lambda: self.render_btn.configure(state="normal", text="Render Audiobook",
                                                          fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER))

        threading.Thread(target=run, daemon=True).start()

    # ========== BookSmith Tab Handlers ========== #

    def _load_epub_pdf(self):
        """Load and process EPUB/PDF file with BookSmith."""
        path = filedialog.askopenfilename(
            filetypes=[
                ("EPUB Files", "*.epub"),
                ("PDF Files", "*.pdf"),
                ("All Supported", "*.epub *.pdf")
            ]
        )
        if not path:
            return

        file_ext = path.lower().split('.')[-1]
        self.booksmith_file_label.configure(text=f"Processing {os.path.basename(path)}...")
        self.booksmith_info_label.configure(text="Please wait...")
        self.process_booksmith_btn.configure(state="disabled")

        def process():
            try:
                from booksmith_module import EPUBProcessor, PDFProcessor

                self.log(f"BookSmith: Processing {file_ext.upper()} file...")

                if file_ext == 'epub':
                    book_data = EPUBProcessor.process(path)
                else:  # pdf
                    def progress(msg):
                        self.log(f"[BookSmith] {msg}")
                    book_data = PDFProcessor.process(path, progress_callback=progress)

                self.booksmith_data = book_data

                # Update UI
                self.ui(lambda: self._display_booksmith_chapters(book_data))
                self.chapter_music_choice = {}
                self.ui(lambda: self.booksmith_file_label.configure(text=f"📖  {book_data.title}"))
                self.ui(lambda: self.booksmith_info_label.configure(
                    text=f"by {book_data.author}  ·  {len(book_data.chapters)} chapters detected"
                ))
                self.log(f"✓ BookSmith: Loaded '{book_data.title}' ({len(book_data.chapters)} chapters)")

            except Exception as e:
                self.log(f"BookSmith error: {str(e)}")
                self.log(traceback.format_exc())
                self.ui(lambda m=str(e): messagebox.showerror("Processing Error", f"Failed to process {file_ext.upper()}:\n{m}"))
                self.ui(lambda: self.booksmith_file_label.configure(text="No book loaded"))
                self.ui(lambda: self.booksmith_info_label.configure(text="Load a book to split it into chapters, review and edit the text."))

        threading.Thread(target=process, daemon=True).start()

    def _display_booksmith_chapters(self, book_data):
        """Fill the chapter table (native widget - fast for any chapter count)."""
        chapters = book_data.chapters
        if not chapters:
            self.chapter_table.clear()
            self.log("ERROR: No chapters found in this file")
            messagebox.showwarning("No Chapters", "No chapters were detected in this file.")
            return
        show_music = bool(
            self.bg_music_enabled_var.get()
            and self.bg_music_mode_var.get() == "per_chapter"
            and self.bg_music_tracks
        )
        rows = []
        for i, ch in enumerate(chapters):
            music = ""
            if show_music:
                t_idx = self.chapter_music_choice.setdefault(i, i % len(self.bg_music_tracks))
                t_idx = min(t_idx, len(self.bg_music_tracks) - 1)
                music = "🎵 " + os.path.basename(self.bg_music_tracks[t_idx])
            rows.append((ch.id, ch.label, len(ch.text.split()), ch.enabled, music))
        self.chapter_table.set_rows(rows, show_music=show_music)
        self.chapter_hint.configure(text="☐ include  ·  🎵 track  ·  select to edit"
                                    if show_music else "☐ include  ·  select to edit")
        self.select_all_btn.configure(state="normal")
        self.deselect_all_btn.configure(state="normal")
        self.process_booksmith_btn.configure(state="normal")
        self._update_selection_label()

    def _update_selection_label(self):
        if not self.booksmith_data:
            self.booksmith_selection_label.configure(text="")
            return
        chs = self.booksmith_data.chapters
        on = [c for c in chs if c.enabled]
        words = sum(len(c.text.split()) for c in on)
        # ~155 spoken words per minute for audiobook narration
        hours = words / 155 / 60
        self.booksmith_selection_label.configure(
            text=f"{len(on)} of {len(chs)} chapters selected  ·  {words:,} words  ·  ≈ {hours:.1f} h of audio")

    def _on_chapter_toggle(self, chapter_idx, enabled=None):
        if self.booksmith_data and chapter_idx < len(self.booksmith_data.chapters):
            if enabled is None:
                enabled = self.chapter_table.enabled(chapter_idx)
            self.booksmith_data.chapters[chapter_idx].enabled = enabled
            self._update_selection_label()

    def _pick_chapter_music(self, chapter_idx, x, y):
        """Popup menu to choose the music track for one chapter."""
        if not self.chapter_table.show_music or not self.bg_music_tracks:
            return
        menu = tk.Menu(self, tearoff=0, bg=T.SURFACE_2, fg=T.TEXT, activebackground=T.ACCENT,
                       activeforeground="white", bd=0, font=(T.FONT_FAMILY, -int(14 * T.ui_scale(self))))
        for t_idx, path in enumerate(self.bg_music_tracks):
            def choose(t=t_idx):
                self.chapter_music_choice[chapter_idx] = t
                self.chapter_table.set_music(chapter_idx, "🎵 " + os.path.basename(self.bg_music_tracks[t]))
            menu.add_command(label=os.path.basename(path), command=choose)
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _show_chapter_preview(self, chapter_idx):
        """Show chapter text in the editor."""
        if not self.booksmith_data or chapter_idx >= len(self.booksmith_data.chapters):
            return
        chapter = self.booksmith_data.chapters[chapter_idx]
        self.current_preview_chapter_idx = chapter_idx
        self.chapter_title_entry.delete(0, "end")
        self.chapter_title_entry.insert(0, chapter.label)
        self.chapter_preview_box.configure(state="normal")
        self.chapter_preview_box.delete("1.0", "end")
        self.chapter_preview_box.insert("1.0", chapter.text)
        self.chapter_preview_box.edit_reset()
        words = len(chapter.text.split())
        self.chapter_stats_label.configure(text=f"{words:,} words  ·  ≈ {words / 155:.0f} min of audio")
        self.save_chapter_btn.configure(state="normal")
        self.discard_chapter_btn.configure(state="normal")

    def _save_chapter_changes(self):
        """Save edited chapter text and title back to the book."""
        if self.current_preview_chapter_idx is None or not self.booksmith_data:
            return
        idx = self.current_preview_chapter_idx
        if idx >= len(self.booksmith_data.chapters):
            return
        chapter = self.booksmith_data.chapters[idx]
        new_label = self.chapter_title_entry.get().strip()
        if new_label and new_label != chapter.label:
            self.log(f"Updated chapter title: '{chapter.label}' → '{new_label}'")
            chapter.label = new_label
            self.chapter_table.set_title(idx, new_label)
        chapter.text = self.chapter_preview_box.get("1.0", "end-1c").strip()
        words = len(chapter.text.split())
        self.chapter_table.set_words(idx, words)
        self.chapter_stats_label.configure(text=f"Saved ✓  ·  {words:,} words  ·  ≈ {words / 155:.0f} min of audio")
        self._update_selection_label()
        self.log(f"✓ Saved changes to chapter {chapter.id}: {chapter.label}")

    def _discard_chapter_changes(self):
        if self.current_preview_chapter_idx is not None:
            self._show_chapter_preview(self.current_preview_chapter_idx)
            self.log("Discarded changes")

    def _select_all_chapters(self):
        self._set_all_chapters(True)

    def _deselect_all_chapters(self):
        self._set_all_chapters(False)

    def _set_all_chapters(self, enabled):
        if not self.booksmith_data:
            return
        self.chapter_table.set_all(enabled)
        for ch in self.booksmith_data.chapters:
            ch.enabled = enabled
        self._update_selection_label()

    def _process_booksmith_to_studio(self):
        """Send the selected chapters to the Studio tab."""
        if not self.booksmith_data:
            messagebox.showwarning("No Book", "Please load an EPUB/PDF file first.")
            return
        chapters = self.booksmith_data.chapters
        enabled_idx = [i for i, ch in enumerate(chapters) if ch.enabled]
        if not enabled_idx:
            messagebox.showwarning("No Chapters Selected", "Please select at least one chapter.")
            return

        # Per-chapter music: the renderer numbers chapters by their position in
        # the manifest (selected chapters only), so map by that position.
        self.bg_music_chapter_map = {}
        if (self.bg_music_enabled_var.get() and self.bg_music_mode_var.get() == "per_chapter"
                and self.bg_music_tracks):
            for pos, i in enumerate(enabled_idx):
                t = self.chapter_music_choice.get(i, i % len(self.bg_music_tracks))
                self.bg_music_chapter_map[pos] = min(t, len(self.bg_music_tracks) - 1)
            self.log(f"Per-chapter music mapping: {len(self.bg_music_chapter_map)} chapters assigned")

        manifest = self.booksmith_data.to_manifest()
        self.book_path = None
        self.book_metadata = {
            "title": manifest["title"],
            "author": manifest["author"],
            "chapter_count": len(manifest["chapters"]),
            "manifest": manifest,
        }
        self.book_is_json = True
        words = sum(len(c["text"].split()) for c in manifest["chapters"])
        self.book_label.configure(text=f"📖  {manifest['title']}")
        self.book_info_label.configure(
            text=f"by {manifest['author']}  ·  {len(manifest['chapters'])} chapters  ·  {words:,} words  ·  from BookSmith")
        self.log(f"✓ Book ready: '{manifest['title']}' with {len(manifest['chapters'])} chapters")
        self._check_render_ready()
        self.tab_view.set(self.TAB_STUDIO)

    def _open_output_folder(self):
        if self.engine: os.startfile(self.engine.output_dir)

if __name__ == "__main__":
    app = Vox1App()
    app.mainloop()
