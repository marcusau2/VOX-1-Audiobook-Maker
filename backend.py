import os
import sys

# --- Path hygiene -----------------------------------------------------------
# When launched from a shell that inherited PYTHONPATH (e.g. a Hermes agent
# venv, or any other interpreter's site-packages), a foreign numpy/torch can
# shadow this app's own install and crash at import with errors like
# 'No module named numpy._core._multiarray_umath' (cp311 ABI on a cp312
# interpreter). Neutralize external path pollution BEFORE importing anything
# that links against numpy. We only sanitize for the VOX-1 app itself; other
# programs are unaffected.
def _sanitize_python_path():
    try:
        import site
        own_site = [p for p in site.getsitepackages() if p]
    except Exception:
        own_site = []
    if not own_site:
        own_site = [os.path.join(sys.prefix, 'Lib', 'site-packages')]
    # Keep sys.path[0] (script dir / cwd) intact; move our own site-packages
    # to the front, ahead of any inherited foreign site-packages. Everything
    # else stays where it was.
    for p in own_site:
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(1, p)
    # Also clear PYTHONPATH so child processes (ffmpeg, subprocess) inherit a
    # clean environment.
    os.environ.pop('PYTHONPATH', None)

_sanitize_python_path()

import torch
import soundfile as sf
import traceback
import shutil
import time
from datetime import datetime
import gc
import subprocess
import json
import hashlib
import random
import re
import difflib
import warnings
import numpy as np

# Suppress noisy Whisper/transformers deprecation warnings
os.environ["TOKENIZERS_PARALLELISM"] = "false"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
warnings.filterwarnings("ignore", message=".*clean_up_tokenization_spaces.*")
warnings.filterwarnings("ignore", message=".*force_decoder_ids.*")
warnings.filterwarnings("ignore", message=".*custom logits processor.*")
warnings.filterwarnings("ignore", message=".*Transcription using a multilingual Whisper.*")

from omnivoice import OmniVoice

# Silence transformers-specific logging (Whisper deprecation messages)
import logging
try:
    logging.getLogger("transformers").setLevel(logging.ERROR)
except Exception:
    pass
# ============================================================================
# LANGUAGES
# ============================================================================

# Shown first in the language picker. OmniVoice supports 600+ languages; any
# other supported name (e.g. "Swahili") or ISO code (e.g. "sw") can be typed in.
COMMON_LANGUAGES = [
    "Auto-detect", "English", "Spanish", "French", "German", "Italian",
    "Portuguese", "Dutch", "Polish", "Russian", "Ukrainian", "Czech", "Swedish",
    "Norwegian", "Danish", "Finnish", "Greek", "Turkish", "Arabic", "Hebrew",
    "Persian", "Hindi", "Bengali", "Urdu", "Tamil", "Telugu", "Chinese",
    "Cantonese", "Japanese", "Korean", "Vietnamese", "Thai", "Indonesian",
    "Malay", "Filipino", "Swahili", "Romanian", "Hungarian",
]

# Scripts written without spaces between words: chunk/QA by character there.
_NO_SPACE_SCRIPTS = re.compile(r'[぀-ヿ㐀-䶿一-鿿가-힯฀-๿က-႟຀-໿ក-៿]')


def resolve_language(name):
    """Map a user-facing language name/code to (display_name, omnivoice_code).

    Returns (display, None) for auto-detect. Raises ValueError if OmniVoice
    does not know the language.
    """
    if name is None or not str(name).strip() or str(name).strip().lower() in ("auto", "auto-detect", "none"):
        return "Auto-detect", None
    raw = str(name).strip()
    from omnivoice.utils.lang_map import LANG_IDS, LANG_NAME_TO_ID
    if raw in LANG_IDS:
        return raw, raw
    code = LANG_NAME_TO_ID.get(raw.lower())
    if code:
        return raw.title() if raw.islower() else raw, code
    raise ValueError(
        f"'{raw}' is not a language OmniVoice knows. Use a full name such as "
        f"'Spanish' or an ISO code such as 'es'.")


# Spelled-out numbers are ignored by the quality check: Whisper often writes
# "thirty" as "30", which is not a rendering error.
_NUMBER_WORDS = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty "
    "sixty seventy eighty ninety hundred thousand million billion trillion first "
    "second third fourth fifth sixth seventh eighth ninth tenth percent dollars".split())


def all_language_names():
    from omnivoice.utils.lang_map import LANG_NAMES
    return sorted(n.title() for n in LANG_NAMES)


# ============================================================================
# PRONUNCIATION DICTIONARY
# ============================================================================

# CMU / ARPAbet phonemes understood by OmniVoice's bracket syntax, e.g.
# "[AE1 CH AH0 S AH0 N]" for "Acheson". Vowels take a stress digit:
# 1 = primary, 2 = secondary, 0 = unstressed.
ARPABET_VOWELS = {"AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW"}
ARPABET_CONSONANTS = {"B", "CH", "D", "DH", "F", "G", "HH", "JH", "K", "L", "M", "N", "NG", "P", "R", "S",
                      "SH", "T", "TH", "V", "W", "Y", "Z", "ZH"}


def normalize_pronunciation(value):
    """Validate a dictionary entry's pronunciation and return it cleaned up.

    Two forms are accepted:
      * phonemes in brackets: "[AE1 CH AH0 S AH0 N]" (English, most reliable)
      * a "sounds like" respelling: "Atcheson" (any language)
    Raises ValueError with a helpful message for malformed phonemes.
    """
    value = " ".join(str(value).split())
    if not value:
        raise ValueError("Pronunciation is empty.")
    if not value.startswith("["):
        if "[" in value or "]" in value:
            raise ValueError("Use brackets only around a full phoneme spelling, e.g. [AE1 CH AH0 S AH0 N].")
        return value
    if not value.endswith("]"):
        raise ValueError("Phoneme spelling must end with ']'.")
    tokens = value[1:-1].upper().split()
    if not tokens:
        raise ValueError("Phoneme spelling is empty.")
    bad = []
    for tok in tokens:
        base, stress = tok.rstrip("012"), tok[len(tok.rstrip("012")):]
        if base in ARPABET_VOWELS and stress in ("0", "1", "2"):
            continue
        if base in ARPABET_VOWELS and stress == "":
            bad.append(f"{tok} (vowels need a stress digit: {tok}0, {tok}1 or {tok}2)")
        elif base in ARPABET_CONSONANTS and stress == "":
            continue
        else:
            bad.append(tok)
    if bad:
        raise ValueError("Unknown phoneme(s): " + ", ".join(bad) +
                         "\nVowels: " + " ".join(sorted(ARPABET_VOWELS)) +
                         "\nConsonants: " + " ".join(sorted(ARPABET_CONSONANTS)))
    return "[" + " ".join(tokens) + "]"


# ============================================================================
# SMART IMPORT (reference clip selection)
# ============================================================================

# OmniVoice clones best from 3-10 s of clean speech that starts and ends on a
# pause. A clip that starts or stops mid-word makes the model's transcript and
# audio disagree, which shows up as garbled words at the start of chunks.
# Every chunk re-reads the reference, so its length also sets render speed:
# a 7 s clip renders ~1.5x faster than a 15 s one.
REF_MIN_S, REF_TARGET_S, REF_MAX_S = 4.0, 8.0, 10.5


def _frame_db(samples, sr, frame_ms=20):
    hop = max(1, int(sr * frame_ms / 1000))
    n = len(samples) // hop
    if n == 0:
        return np.array([]), hop
    frames = samples[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    return 20 * np.log10(rms + 1e-9), hop


def select_reference_segment(samples, sr, min_s=REF_MIN_S, target_s=REF_TARGET_S, max_s=REF_MAX_S):
    """Pick the best (start, end) sample range for voice cloning.

    The range always starts and ends inside a pause (never mid-word), lasts
    between min_s and max_s seconds, and is chosen for dense, evenly-voiced
    speech close to target_s seconds. Returns None if no pause-bounded range
    fits (caller should then keep the audio as-is).
    """
    db, hop = _frame_db(samples, sr)
    if len(db) == 0:
        return None
    fps = sr / hop
    loud = np.percentile(db, 95)
    is_speech = db > max(loud - 30.0, -60.0)

    # Pauses: runs of >=180 ms below the speech threshold. A file edge only
    # counts if it is actually silent (>=80 ms) - clips are often cut mid-word.
    min_pause, min_edge = int(0.18 * fps), max(1, int(0.08 * fps))
    pauses = []  # (first_silent_frame, last_silent_frame+1)
    i, n = 0, len(db)
    while i < n:
        if not is_speech[i]:
            j = i
            while j < n and not is_speech[j]:
                j += 1
            at_edge = i == 0 or j == n
            if j - i >= min_pause or (at_edge and j - i >= min_edge):
                pauses.append((i, j))
            i = j
        else:
            i += 1

    pad = int(0.2 * fps)
    best, best_score = None, -1e9
    for a in range(len(pauses)):
        start = max(pauses[a][0], pauses[a][1] - pad)
        for b in range(a + 1, len(pauses)):
            end = min(pauses[b][1], pauses[b][0] + pad)
            dur = (end - start) / fps
            if dur < min_s:
                continue
            if dur > max_s:
                break
            seg_speech = is_speech[start:end]
            density = seg_speech.mean()
            voiced = db[start:end][seg_speech]
            evenness = 1.0 / (1.0 + (voiced.std() if len(voiced) else 10.0) / 6.0)
            closeness = 1.0 - abs(dur - target_s) / max_s
            score = density * 0.5 + evenness * 0.3 + closeness * 0.2
            if score > best_score:
                best, best_score = (start * hop, min(len(samples), end * hop)), score
    return best


def _load_mono(path):
    """Load any audio file as mono float32 (pydub handles mp3/m4a via ffmpeg)."""
    try:
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        return data.mean(axis=1), sr
    except Exception:
        from pydub import AudioSegment
        seg = AudioSegment.from_file(path).set_channels(1)
        arr = np.array(seg.get_array_of_samples()).astype(np.float32)
        return arr / float(1 << (8 * seg.sample_width - 1)), seg.frame_rate


def _edge_fade(samples, sr, ms=15):
    n = min(len(samples) // 2, int(sr * ms / 1000))
    if n > 0:
        samples = samples.copy()
        samples[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        samples[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return samples


def smart_import_audio(input_path, log_callback=None, output_dir="VOX-Output"):
    """
    Prepare an audio file for voice cloning:
    - mono, original sample rate, volume untouched
    - picks a 4-10 s stretch of clean, dense speech that begins and ends on a
      pause (never cuts a word in half)
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    log("Smart Import: Loading audio file...")
    samples, sr = _load_mono(input_path)
    total = len(samples) / sr

    rng = select_reference_segment(samples, sr)
    if rng is None:
        log("Smart Import: No clean pause-to-pause segment found, keeping the whole clip "
            "(for best results use 5-10 s of clear speech with pauses).")
        start, end = 0, len(samples)
    else:
        start, end = rng
    clip = _edge_fade(samples[start:end], sr)

    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(input_path))[0]
    stem = "".join(c for c in stem if c.isalnum() or c in " -_").strip() or "voice"
    output_path = os.path.join(output_dir, f"{stem}_optimized.wav")
    sf.write(output_path, clip, sr)

    s0, s1 = start / sr, end / sr
    return output_path, (f"Selected {s1 - s0:.1f}s of clean speech "
                         f"({int(s0 // 60)}:{s0 % 60:04.1f}-{int(s1 // 60)}:{s1 % 60:04.1f} of {total:.1f}s), "
                         f"starting and ending on a pause")



# ============================================================================
# AUDIO ENGINE
# ============================================================================

class AudioEngine:
    def __init__(self, log_callback=print, batch_size=2, chunk_size=400,
                 guidance_scale=2.0, num_step=32, class_temperature=0.0, speed=1.0,
                 language="English", quality_check=True):
        self.log = log_callback
        self.batch_size = batch_size
        self.chunk_size = chunk_size

        self.guidance_scale = guidance_scale
        self.num_step = num_step
        self.class_temperature = class_temperature
        self.speed = speed
        self.quality_check = quality_check
        self.pronunciations = {}
        self._pron_re = None
        try:
            self.set_language(language)
        except ValueError as e:
            self.log(f"{e} Falling back to auto-detect.")
            self.language_name, self.language = "Auto-detect", None

        # Background music state
        self.bg_music_enabled = False
        self.bg_music_tracks = []          # list of file paths
        self.bg_music_mode = "simple"       # "simple" or "per_chapter"
        self.bg_music_chapter_map = {}      # chapter_idx → track_idx (per_chapter mode)
        self.bg_music_volume_db = -25       # reduction in dB (negative = quieter)
        self.bg_music_fade_ms = 3000        # fade in/out duration
        self.bg_music_random = False        # random track selection (simple mode)
        self._bg_music_last_track_idx = None  # last random track to avoid immediate repeat
        self._bg_music_cache = {}           # path → AudioSegment

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.log(f"Initializing AudioEngine on {self.device}...")

        if self.device == "cuda":
            torch.backends.cudnn.benchmark = False
            torch.backends.cudnn.deterministic = False
            torch.cuda.empty_cache()
            self._check_vram()

        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.temp_dir = os.path.join(self.base_dir, "temp_work")
        self.output_dir = os.path.join(self.base_dir, "Output")
        self.models_dir = os.path.join(self.base_dir, "models")

        os.makedirs(self.temp_dir, exist_ok=True)
        os.makedirs(self.output_dir, exist_ok=True)
        os.makedirs(self.models_dir, exist_ok=True)

        os.environ['HF_HOME'] = self.models_dir
        os.environ['TRANSFORMERS_CACHE'] = self.models_dir
        os.environ['HF_HUB_CACHE'] = self.models_dir
        os.environ['XDG_CACHE_HOME'] = self.models_dir
        # Opt out of HuggingFace Hub's Xet storage backend. Xet stores blobs as
        # .incomplete files and re-fetches them on every launch instead of
        # trusting the local cache, which reads as "re-downloads every time".
        # Classic (non-Xet) caching downloads each file once and reuses it.
        os.environ['HF_HUB_DISABLE_XET'] = '1'
        self.log(f"Models will be cached to: {self.models_dir}")

        self._setup_ffmpeg()

        self.model = None
        self._load_model()

    def _check_vram(self):
        try:
            total_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
            used_gb = torch.cuda.memory_allocated(0) / (1024**3)
            free_gb = total_gb - used_gb
            self.log(f"GPU: {torch.cuda.get_device_name(0)}")
            self.log(f"Total VRAM: {total_gb:.1f} GB | Available: {free_gb:.1f} GB")
        except Exception as e:
            self.log(f"Could not detect VRAM: {e}")

    def _log_vram(self, stage):
        if self.device == "cuda":
            allocated = torch.cuda.memory_allocated() / 1024**3
            reserved = torch.cuda.memory_reserved() / 1024**3
            total = torch.cuda.get_device_properties(0).total_memory / 1024**3
            percent = (reserved / total) * 100
            self.log(f"[{stage}] VRAM: Alloc {allocated:.2f}GB | Rsrv {reserved:.2f}GB / {total:.1f}GB ({percent:.0f}%)")

    def _setup_ffmpeg(self):
        try:
            result = subprocess.run(['ffmpeg', '-version'], capture_output=True, timeout=5)
            if result.returncode == 0:
                self.log("Using system ffmpeg (found in PATH)")
                return
        except Exception:
            pass

        if getattr(sys, 'frozen', False):
            bundle_dir = sys._MEIPASS
        else:
            bundle_dir = self.base_dir

        bundled = os.path.join(bundle_dir, 'ffmpeg_bundle', 'ffmpeg.exe')
        if os.path.exists(bundled):
            ffmpeg_dir = os.path.dirname(bundled)
            os.environ['PATH'] = ffmpeg_dir + os.pathsep + os.environ.get('PATH', '')
            self.log("Using bundled ffmpeg (system version not found)")
        else:
            self.log("WARNING: ffmpeg not found (neither system nor bundled)")

    def _load_model(self):
        model_id = "k2-fsa/OmniVoice"
        # Check whether the model is already present in the local cache BEFORE
        # calling from_pretrained, so we can report cache-hit vs. fresh
        # download and avoid the impression of re-downloading.
        cached = self._model_is_cached(model_id)
        if cached:
            self.log(f"OmniVoice model found in local cache — loading without network access...")
        else:
            self.log(f"OmniVoice model not in cache — downloading from HuggingFace ({model_id})...")
        try:
            dtype_config = torch.float16
            if self.device == "cuda":
                try:
                    major = torch.cuda.get_device_capability()[0]
                    if major >= 8:
                        dtype_config = torch.bfloat16
                        self.log(f"GPU arch {major}.x — using bfloat16")
                    else:
                        self.log(f"GPU arch {major}.x — using float16")
                except Exception:
                    self.log("Could not detect GPU arch, defaulting to float16")

            self.model = OmniVoice.from_pretrained(
                model_id,
                device_map=f"{self.device}:0" if self.device != "cpu" else self.device,
                dtype=dtype_config,
                load_asr=True,
            )
            self.log(f"OmniVoice loaded successfully. Sampling rate: {self.model.sampling_rate} Hz")
            self._log_vram("After Load")
        except Exception as e:
            self.log(f"Error loading OmniVoice: {e}")
            self.log(traceback.format_exc())
            raise

    def _model_is_cached(self, model_id):
        """Return True if the repo appears fully present in the local HF cache."""
        try:
            from huggingface_hub import scan_cache_dir
            cache = scan_cache_dir(self.models_dir)
            for repo in cache.repos:
                if repo.repo_id == model_id and repo.repo_type == "model" and repo.refs:
                    return True
        except Exception:
            pass
        # Fallback: a resolved snapshot with the weights present.
        base = os.path.join(
            self.models_dir, f"models--{model_id.replace('/', '--')}", "snapshots"
        )
        if not os.path.isdir(base):
            return False
        for name in sorted(os.listdir(base)):
            p = os.path.join(base, name)
            if os.path.isdir(p) and os.path.exists(os.path.join(p, "model.safetensors")):
                return True
        return False

    def _unload_model(self):
        if self.model is not None:
            del self.model
            self.model = None
            gc.collect()
            if self.device == "cuda":
                torch.cuda.empty_cache()
                torch.cuda.synchronize()

    # -------------------------------------------------------------------
    # Background Music
    # -------------------------------------------------------------------

    def set_background_music(self, enabled=False, tracks=None, mode="simple",
                              chapter_map=None, volume_db=-25, fade_ms=3000,
                              randomize=False):
        """
        Configure background music for rendering.

        Args:
            enabled: whether to mix in background music
            tracks: list of file paths to music tracks
            mode: "simple" (cycle through tracks) or "per_chapter" (use chapter_map)
            chapter_map: dict of chapter_idx → track_idx
            volume_db: volume reduction in dB (negative, e.g. -25)
            fade_ms: fade in/out duration in milliseconds
            randomize: random track selection (no immediate repeat)
        """
        self.bg_music_enabled = enabled
        if tracks is not None:
            self.bg_music_tracks = list(tracks)
            # Clear cache when tracks change
            self._bg_music_cache.clear()
        self.bg_music_mode = mode
        if chapter_map is not None:
            self.bg_music_chapter_map = dict(chapter_map)
        self.bg_music_volume_db = volume_db
        self.bg_music_fade_ms = fade_ms
        self.bg_music_random = randomize
        if not randomize:
            self._bg_music_last_track_idx = None

    def _get_music_track(self, chapter_idx):
        """Determine starting track index for a chapter (per-chapter mode only)."""
        if not self.bg_music_tracks:
            return None
        if self.bg_music_mode == "per_chapter":
            return self.bg_music_chapter_map.get(chapter_idx, chapter_idx % len(self.bg_music_tracks))
        # For non-per-chapter modes, the starting track is determined during mixing
        return None

    def _pick_random_track(self):
        """Pick a random track index, avoiding immediate repeat of the last one."""
        if not self.bg_music_tracks:
            return None
        if len(self.bg_music_tracks) == 1:
            return 0
        candidates = list(range(len(self.bg_music_tracks)))
        if self._bg_music_last_track_idx is not None and len(candidates) > 1:
            candidates.remove(self._bg_music_last_track_idx)
        chosen = random.choice(candidates)
        self._bg_music_last_track_idx = chosen
        return chosen

    def _pick_sequential_track(self):
        """Pick the next track in sequence, wrapping around."""
        if not self.bg_music_tracks:
            return None
        if self._bg_music_last_track_idx is None:
            chosen = 0
        else:
            chosen = (self._bg_music_last_track_idx + 1) % len(self.bg_music_tracks)
        self._bg_music_last_track_idx = chosen
        return chosen

    def _load_music_segment(self, track_path):
        """Load a music file, caching the AudioSegment."""
        if track_path not in self._bg_music_cache:
            from pydub import AudioSegment
            seg = AudioSegment.from_file(track_path)
            if seg.channels > 1:
                seg = seg.set_channels(1)
            self._bg_music_cache[track_path] = seg
        return self._bg_music_cache[track_path]

    def _build_music_playlist(self, chapter_duration_ms, chapter_idx=0):
        """
        Build a list of (AudioSegment, is_last) for the music to fill chapter_duration_ms.
        Tracks play through naturally — when one ends, the next begins.
        """
        from pydub import AudioSegment
        playlist_segments = []
        remaining = chapter_duration_ms

        while remaining > 0:
            # Determine which track to play next
            if self.bg_music_mode == "per_chapter":
                track_idx = self._get_music_track(chapter_idx)
                if track_idx is None:
                    break
            elif self.bg_music_random:
                track_idx = self._pick_random_track()
            else:
                track_idx = self._pick_sequential_track()

            if track_idx is None or track_idx >= len(self.bg_music_tracks):
                break

            track_path = self.bg_music_tracks[track_idx]
            if not os.path.exists(track_path):
                self.log(f"Music file not found: {track_path}")
                continue

            try:
                seg = self._load_music_segment(track_path)
                # Apply volume reduction
                seg = seg + self.bg_music_volume_db

                if len(seg) <= remaining:
                    # Full track fits
                    playlist_segments.append(seg)
                    remaining -= len(seg)
                else:
                    # Last partial track
                    trimmed = seg[:remaining]
                    playlist_segments.append(trimmed)
                    remaining = 0
            except Exception as e:
                self.log(f"Error loading music track: {e}")
                continue

        return playlist_segments

    def _apply_background_music(self, audio_segment, chapter_idx=0):
        """
        Mix background music into the given audio segment.
        Builds a playlist of full tracks that play through naturally.
        When a track ends, the next random/sequential track begins.
        Returns the mixed AudioSegment (or original if music is disabled).
        """
        if not self.bg_music_enabled or not self.bg_music_tracks:
            return audio_segment

        try:
            chapter_duration = len(audio_segment)
            if chapter_duration < 100:  # Skip if chapter is tiny
                return audio_segment

            segments = self._build_music_playlist(chapter_duration, chapter_idx)
            if not segments:
                return audio_segment

            # Concatenate segments with crossfade between tracks
            crossfade_ms = min(500, chapter_duration // 4)
            if len(segments) == 1:
                music = segments[0]
            else:
                music = segments[0]
                for seg in segments[1:]:
                    cf = min(crossfade_ms, len(music), len(seg))
                    music = music.append(seg, crossfade=cf)

            # Ensure exact length match
            if len(music) > chapter_duration:
                music = music[:chapter_duration]
            elif len(music) < chapter_duration:
                from pydub import AudioSegment
                music = music + AudioSegment.silent(duration=chapter_duration - len(music))

            # Apply chapter-level fade in/out
            fade_ms = min(self.bg_music_fade_ms, chapter_duration // 2)
            if fade_ms > 0:
                music = music.fade_in(fade_ms).fade_out(fade_ms)

            # Overlay
            return audio_segment.overlay(music)

        except Exception as e:
            self.log(f"Error applying background music: {e}")
            return audio_segment


    # -------------------------------------------------------------------
    # Generation helpers
    # -------------------------------------------------------------------

    # Pauses inserted between rendered chunks.
    SENTENCE_PAUSE_MS = 300
    PARAGRAPH_PAUSE_MS = 750
    CHAPTER_LEAD_MS = 500
    CHAPTER_TAIL_MS = 1200

    # Final loudness: OmniVoice output sits around -28 dB, well below
    # audiobook norms (ACX: -18 to -23 dB RMS, peaks under -3 dB).
    LOUDNORM = "loudnorm=I=-19:TP=-3:LRA=11"

    # Quality check thresholds
    QA_MAX_WORD_ERROR = 0.25     # >25% of words wrong => re-render
    QA_RATE_LOW, QA_RATE_HIGH = 0.55, 1.8   # chars/sec vs book median
    QA_MAX_ATTEMPTS = 3          # first try + 2 retries

    def set_language(self, language):
        """Set synthesis language by name or ISO code ('Auto-detect' = None)."""
        display, code = resolve_language(language)
        self.language_name, self.language = display, code
        return display

    def _is_english(self):
        return self.language in (None, "en")

    def _gen_kwargs(self):
        return dict(
            language=self.language,
            guidance_scale=self.guidance_scale,
            num_step=self.num_step,
            class_temperature=self.class_temperature,
            speed=self.speed,
            fade_duration=0.0,
            pad_duration=0.0,
        )

    @staticmethod
    def _to_numpy(wav):
        if hasattr(wav, 'cpu'):
            wav = wav.cpu().float().numpy()
        return np.asarray(wav, dtype=np.float32).reshape(-1)

    def _load_voice(self, voice_path):
        """Load a reference voice, trimming long clips to a pause-bounded 4-10 s
        segment (long or mid-word clips are a major source of artifacts)."""
        samples, sr = _load_mono(voice_path)
        dur = len(samples) / sr
        if dur > REF_MAX_S + 0.5:
            rng = select_reference_segment(samples, sr)
            if rng:
                samples = _edge_fade(samples[rng[0]:rng[1]], sr)
                self.log(f"Voice clip is {dur:.1f}s; using a clean {len(samples) / sr:.1f}s "
                         f"segment that starts and ends on a pause.")
        return samples, sr

    def _make_voice_prompt(self, voice_path):
        samples, sr = self._load_voice(voice_path)
        return self.model.create_voice_clone_prompt(
            ref_audio=(torch.from_numpy(samples), sr), ref_text=None)

    # -------------------------------------------------------------------
    # Voice Design / Clone previews
    # -------------------------------------------------------------------

    def create_voice_design(self, text, description, output_filename="preview_design.wav"):
        output_path = os.path.join(self.output_dir, output_filename)
        self.log("Generating Voice Design...")
        kw = self._gen_kwargs()
        kw.update(fade_duration=0.1, pad_duration=0.1)
        wav = self.model.generate(text=self._prepare_text(text), instruct=description, **kw)[0]
        sf.write(output_path, self._to_numpy(wav), self.model.sampling_rate)
        return output_path

    def create_voice_clone_preview(self, text, ref_audio_path, output_filename="preview_clone.wav"):
        output_path = os.path.join(self.output_dir, output_filename)
        self.log("Cloning voice...")
        prompt = self._make_voice_prompt(ref_audio_path)
        kw = self._gen_kwargs()
        kw.update(fade_duration=0.1, pad_duration=0.1)
        wav = self.model.generate(text=self._prepare_text(text), voice_clone_prompt=prompt, **kw)[0]
        sf.write(output_path, self._to_numpy(wav), self.model.sampling_rate)
        return output_path

    # -------------------------------------------------------------------
    # Book rendering (TXT and manifest share one pipeline)
    # -------------------------------------------------------------------

    def render_book(self, text_file_path, master_voice_path, progress_callback=None, stop_event=None):
        if text_file_path.lower().endswith((".epub", ".pdf")):
            raise RuntimeError("Please convert EPUB/PDF to TXT first or use the BookSmith tab.")
        with open(text_file_path, 'r', encoding='utf-8') as f:
            full_text = f.read()
        name = os.path.splitext(os.path.basename(text_file_path))[0]
        chapters = [{"label": name, "text": full_text}]
        files = self._render_chapters(chapters, master_voice_path, name, progress_callback, stop_event)
        if files is None:
            return None
        out_path = os.path.join(self.output_dir, f"{name}_audiobook.mp3")
        cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-i', files[0], '-af', self.LOUDNORM,
               '-ar', str(self.model.sampling_rate), '-c:a', 'libmp3lame', '-b:a', '128k', out_path]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
        if proc.returncode != 0:
            raise RuntimeError(f"FFMPEG failed to write MP3:\n{proc.stderr}")
        os.unlink(files[0])
        try:
            os.rmdir(os.path.dirname(files[0]))  # only removes it if empty
        except OSError:
            pass
        self.log(f"SUCCESS: Saved to {out_path}")
        return out_path

    def render_from_manifest_dict(self, manifest, master_voice_path, progress_callback=None, stop_event=None, chunk_size=None):
        return self._render_from_manifest_data(manifest, master_voice_path, progress_callback, stop_event, chunk_size=chunk_size)

    def render_from_manifest(self, json_path, master_voice_path, progress_callback=None, stop_event=None, chunk_size=None):
        with open(json_path, 'r', encoding='utf-8') as f:
            manifest = json.load(f)
        return self._render_from_manifest_data(manifest, master_voice_path, progress_callback, stop_event, chunk_size=chunk_size)

    def _render_from_manifest_data(self, manifest, master_voice_path, progress_callback=None, stop_event=None, chunk_size=None):
        if chunk_size is not None:
            self.chunk_size = int(chunk_size)
        book_title = manifest.get("title", "Untitled")
        author = manifest.get("author", "Unknown")
        chapters = []
        for idx, ch in enumerate(manifest.get("chapters", [])):
            chapters.append({"label": ch.get("label", f"Chapter {idx + 1}"),
                             "id": ch.get("id", idx + 1), "text": ch.get("text", "")})

        clean_title = "".join(c for c in book_title if c.isalnum() or c in ' -_').strip() or "Untitled"
        files = self._render_chapters(chapters, master_voice_path, clean_title, progress_callback, stop_event)
        if files is None:
            return None
        if not files:
            raise RuntimeError("No audio generated")

        book_output_dir = os.path.dirname(files[0])
        clean_author = "".join(c for c in author if c.isalnum() or c in ' -_').strip()
        filename = f"{clean_title} - {clean_author}.m4b" if clean_author else f"{clean_title}.m4b"
        m4b_path = os.path.join(book_output_dir, filename)
        chapters_info = [{'title': ch["label"]} for ch in chapters if ch.get("_file")]
        self._create_m4b_with_chapters(files, chapters_info, m4b_path, book_title=book_title, artist=author)

        self.log("Cleaning up intermediate chapter files...")
        for f in files:
            try:
                os.unlink(f)
            except OSError:
                pass
        self.log(f"SUCCESS: Saved to {m4b_path}")
        return m4b_path

    def _cache_key_base(self, voice_path):
        h = hashlib.md5()
        with open(voice_path, 'rb') as f:
            h.update(f.read())
        h.update(json.dumps([self.language, self.guidance_scale, self.num_step,
                             self.class_temperature, round(self.speed, 3), self.chunk_size]).encode())
        return h.hexdigest()

    def _render_chapters(self, chapters, master_voice_path, book_name, progress_callback, stop_event):
        """Render every chapter and write one WAV per chapter.

        All chunks of the whole book are batched together (sorted by length) so
        the GPU always works on full, evenly-sized batches. Each finished chunk
        is cached on disk, so a stopped or crashed render resumes where it left
        off. Returns the list of chapter WAV paths, or None if stopped.
        """
        t_start = time.time()
        self.log(f"Language: {self.language_name} | steps {self.num_step} | guidance {self.guidance_scale} | "
                 f"chunk {self.chunk_size} chars | batch {self.batch_size} | "
                 f"quality check {'ON' if self.quality_check else 'OFF'}")

        self.log("Preparing voice...")
        voice_prompt = self._make_voice_prompt(master_voice_path)

        # Plan all chunks
        base = self._cache_key_base(master_voice_path)
        cache_dir = os.path.join(self.temp_dir, "chunk_cache", hashlib.md5((base + book_name).encode()).hexdigest()[:12])
        os.makedirs(cache_dir, exist_ok=True)
        items = []  # dicts: text, pause_ms, chapter, path
        for ci, ch in enumerate(chapters):
            for text, pause in self._plan_chunks(ch["text"], self.chunk_size):
                # Keyed on the text actually spoken, so editing the
                # pronunciation dictionary re-renders only affected chunks.
                key = hashlib.md5((base + self._prepare_text(text)).encode('utf-8')).hexdigest()[:16]
                items.append({"text": text, "pause": pause, "chapter": ci,
                              "path": os.path.join(cache_dir, f"{key}.wav")})
        if not items:
            raise RuntimeError("No text to render.")

        todo = [it for it in items if not os.path.exists(it["path"])]
        done_before = len(items) - len(todo)
        if done_before:
            self.log(f"Resuming: {done_before}/{len(items)} chunks already rendered.")
        self.log(f"Rendering {len(todo)} chunks across {len(chapters)} chapter(s)...")

        ok = self._render_items(todo, voice_prompt, len(items), done_before, progress_callback, stop_event)
        if not ok:
            self.log("Render stopped. Progress is saved - render the same book again to resume.")
            return None

        # Assemble chapters
        self.log("Assembling chapters...")
        book_output_dir = os.path.join(self.output_dir, book_name)
        os.makedirs(book_output_dir, exist_ok=True)
        sr = self.model.sampling_rate
        files = []
        for ci, ch in enumerate(chapters):
            ch_items = [it for it in items if it["chapter"] == ci]
            if not ch_items:
                continue
            parts = [np.zeros(int(sr * self.CHAPTER_LEAD_MS / 1000), dtype=np.float32)]
            for k, it in enumerate(ch_items):
                audio, _ = sf.read(it["path"], dtype="float32")
                parts.append(audio)
                pause = self.CHAPTER_TAIL_MS if k == len(ch_items) - 1 else it["pause"]
                parts.append(np.zeros(int(sr * pause / 1000), dtype=np.float32))
            chapter_audio = np.concatenate(parts)
            chapter_audio = self._apply_background_music_np(chapter_audio, sr, ci)

            safe_label = "".join(c if c.isalnum() or c in " -_" else "_" for c in ch["label"]).strip().replace(" ", "_")[:80]
            out_path = os.path.join(book_output_dir, f"{ci + 1:02d}_{safe_label or 'chapter'}.wav")
            sf.write(out_path, np.clip(chapter_audio, -1.0, 1.0), sr, subtype="PCM_16")
            ch["_file"] = out_path
            files.append(out_path)

        shutil.rmtree(cache_dir, ignore_errors=True)
        total_audio = sum(sf.info(f).duration for f in files)
        elapsed = time.time() - t_start
        self.log(f"Rendered {total_audio / 60:.1f} min of audio in {elapsed / 60:.1f} min "
                 f"({total_audio / max(elapsed, 1e-6):.1f}x real-time).")
        return files

    def _render_items(self, todo, voice_prompt, total, done_before, progress_callback, stop_event):
        """Generate audio for every item in `todo`, writing each to item['path'].
        Returns False if stopped by the user."""
        sr = self.model.sampling_rate
        pending = sorted(todo, key=lambda it: -len(it["text"]))
        attempts = {id(it): 0 for it in pending}
        best = {}  # id -> (score, audio) best attempt so far, used if all retries fail QA
        batch_size = max(1, int(self.batch_size))
        done = done_before
        rates = []  # chars/sec of accepted chunks, for the speaking-rate check
        n_retried = 0

        while pending:
            if stop_event and stop_event.is_set():
                return False
            batch, pending = pending[:batch_size], pending[batch_size:]
            t0 = time.time()
            try:
                wavs = self.model.generate(text=[self._prepare_text(it["text"]) for it in batch],
                                           voice_clone_prompt=voice_prompt, **self._gen_kwargs())
            except torch.OutOfMemoryError:
                torch.cuda.empty_cache()
                if batch_size == 1:
                    raise
                batch_size = max(1, batch_size // 2)
                self.log(f"Out of GPU memory - lowering batch size to {batch_size} and retrying.")
                pending = batch + pending
                continue
            wavs = [self._to_numpy(w) for w in wavs]
            gen_time = time.time() - t0

            verdicts = self._quality_check(batch, wavs, sr, rates) if self.quality_check else [(True, 0.0, "")] * len(batch)
            retry = []
            for it, wav, (passed, score, reason) in zip(batch, wavs, verdicts):
                attempts[id(it)] += 1
                prev = best.get(id(it))
                if prev is None or score < prev[0]:
                    best[id(it)] = (score, wav)
                if passed or attempts[id(it)] >= self.QA_MAX_ATTEMPTS:
                    final = wav if passed else best[id(it)][1]
                    if not passed:
                        self.log(f"  ! Kept best of {self.QA_MAX_ATTEMPTS} attempts ({reason}): \"{it['text'][:70]}...\"")
                    sf.write(it["path"], final, sr)
                    best.pop(id(it), None)
                    rates.append(len(it["text"]) / max(len(final) / sr, 1e-3))
                    done += 1
                else:
                    n_retried += 1
                    self.log(f"  ↻ Re-rendering chunk ({reason}): \"{it['text'][:60]}...\"")
                    retry.append(it)
            # Retries go to the front so they finish with their neighbours.
            pending = retry + pending

            audio_s = sum(len(w) for w in wavs) / sr
            msg = f"[{datetime.now():%H:%M:%S}] {done}/{total} chunks ({100 * done / total:.0f}%) | {audio_s / max(gen_time, 1e-6):.1f}x real-time"
            if self.device == "cuda":
                free, total_mem = torch.cuda.mem_get_info()
                msg += f" | VRAM free {free / 2**30:.1f} GB"
                # On Windows, a nearly-full GPU silently spills into system RAM
                # and gets many times slower instead of raising out-of-memory.
                if free < 0.6 * 2**30 and batch_size > 1:
                    batch_size = max(1, batch_size - max(1, batch_size // 4))
                    msg += f" (low - batch lowered to {batch_size})"
            self.log(msg)
            if progress_callback:
                progress_callback(done / total)

        if n_retried:
            self.log(f"Quality check re-rendered {n_retried} chunk(s).")
        return True

    # -------------------------------------------------------------------
    # Quality check
    # -------------------------------------------------------------------

    def _ensure_asr(self):
        if getattr(self.model, "_asr_pipe", None) is None:
            self.log("Loading Whisper for quality checks...")
            self.model.load_asr_model()
        return self.model._asr_pipe

    def _whisper_language(self):
        if self.language is None:
            return None
        try:
            from transformers.models.whisper.tokenization_whisper import LANGUAGES
            return self.language if self.language in LANGUAGES else False
        except Exception:
            return None

    @staticmethod
    def _qa_tokens(text, by_char):
        text = text.lower()
        if by_char:
            return [c for c in text if c.isalnum() and not c.isdigit()]
        words = re.findall(r"[^\W\d_]+", text)
        return [w for w in words if w not in _NUMBER_WORDS]

    def _quality_check(self, batch, wavs, sr, rates):
        """Return (passed, score, reason) per chunk.

        Checks speaking rate against the book's running median (catches
        stretched, rushed, truncated or silent output) and, where Whisper
        supports the language, how many words actually came out right.
        """
        results = []
        median_rate = float(np.median(rates)) if len(rates) >= 5 else None
        wl = self._whisper_language()
        heard = [None] * len(batch)
        if wl is not False:
            try:
                asr = self._ensure_asr()
                kw = {"generate_kwargs": {"language": wl, "task": "transcribe"}} if wl else {}
                inputs = [{"raw": w, "sampling_rate": sr} for w in wavs]
                outs = asr(inputs, batch_size=min(8, len(inputs)), **kw)
                heard = [o["text"] for o in outs]
            except Exception as e:
                self.log(f"Quality check (ASR) unavailable: {e}")
        for it, wav, hyp in zip(batch, wavs, heard):
            text = it["text"]
            dur = len(wav) / sr
            rate = len(text) / max(dur, 1e-3)
            reasons, score = [], 0.0
            if dur < 0.3 or np.abs(wav).max() < 1e-3:
                reasons.append("no audio")
                score += 10
            if median_rate and not (self.QA_RATE_LOW * median_rate <= rate <= self.QA_RATE_HIGH * median_rate):
                reasons.append(f"speaking rate {rate / median_rate:.1f}x normal")
                score += abs(np.log(rate / median_rate))
            if hyp is not None:
                by_char = bool(_NO_SPACE_SCRIPTS.search(text))
                ref_t, hyp_t = self._qa_tokens(text, by_char), self._qa_tokens(hyp, by_char)
                if len(ref_t) >= 3:
                    sm = difflib.SequenceMatcher(None, ref_t, hyp_t, autojunk=False)
                    errs = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal")
                    wer = errs / len(ref_t)
                    score += wer
                    if wer > self.QA_MAX_WORD_ERROR:
                        reasons.append(f"{wer:.0%} of words wrong")
            results.append((not reasons, score, ", ".join(reasons)))
        return results

    # -------------------------------------------------------------------
    # Background music on numpy audio
    # -------------------------------------------------------------------

    def _apply_background_music_np(self, audio, sr, chapter_idx):
        if not self.bg_music_enabled or not self.bg_music_tracks:
            return audio
        from pydub import AudioSegment
        pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        seg = AudioSegment(pcm.tobytes(), frame_rate=sr, sample_width=2, channels=1)
        mixed = self._apply_background_music(seg, chapter_idx=chapter_idx)
        mixed = mixed.set_frame_rate(sr).set_channels(1).set_sample_width(2)
        return np.array(mixed.get_array_of_samples()).astype(np.float32) / 32768.0

    # -------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------

    def _clear_temp_dir(self):
        try:
            for f in os.listdir(self.temp_dir):
                fp = os.path.join(self.temp_dir, f)
                if os.path.isfile(fp):
                    os.unlink(fp)
                elif os.path.isdir(fp):
                    shutil.rmtree(fp)
        except Exception:
            pass

    def clear_converted_files(self):
        self._clear_temp_dir()

    # Abbreviations whose period must not be treated as a sentence boundary.
    _ABBREVIATION_TOKENS = frozenset([
        "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
        "e.g", "i.e", "no", "nos", "fig", "figs", "p", "pp", "vol", "vols",
        "ed", "eds", "trans", "approx", "dept", "est", "gen", "gov", "inc",
        "ltd", "co", "corp", "univ", "u.s", "u.k", "u.n", "u.s.s.r", "u.s.a",
        "a.m", "p.m", "b.c", "a.d", "d.c", "al", "cf", "esp", "ibid", "op",
        "cit", "sec", "min", "hr", "sq", "ft", "in", "lbs", "ch", "chs",
    ])

    _SENTENCE_END = '.!?。！？;؟।'
    _CLOSING = set('"\')]”’』」）»')

    def set_pronunciations(self, entries):
        """entries: {word_or_phrase: pronunciation}. Matching is whole-word and
        case-insensitive; possessives ("Acheson's") match too. Longer entries
        win over shorter ones ("Achesonians" before "Acheson")."""
        clean = {}
        for word, pron in (entries or {}).items():
            word = " ".join(str(word).split())
            if word:
                clean[word] = normalize_pronunciation(pron)
        self.pronunciations = clean
        if clean:
            words = sorted(clean, key=len, reverse=True)
            self._pron_lookup = {w.lower(): clean[w] for w in words}
            self._pron_re = re.compile(r"(?<![\w\[])(" + "|".join(re.escape(w) for w in words) + r")(?![\w\]])",
                                       re.IGNORECASE)
        else:
            self._pron_re = None

    def _apply_pronunciations(self, text):
        if not self._pron_re:
            return text
        return self._pron_re.sub(lambda m: self._pron_lookup[m.group(1).lower()], text)

    def _prepare_text(self, text):
        """Final per-chunk text cleanup before synthesis. (The quality check
        compares against the original text, not this.)"""
        if self._is_english():
            text = self._normalize_numbers_for_tts(text)
        return self._apply_pronunciations(text)

    def preview_pronunciation(self, word, pronunciation, voice_path=None, output_filename="preview_pronunciation.wav"):
        """Speak a word with a candidate pronunciation (in the master voice if given)."""
        pron = normalize_pronunciation(pronunciation)
        text = f"{pron}. I said, {pron}, and I will say it once more: {pron}."
        kw = self._gen_kwargs()
        kw.update(fade_duration=0.1, pad_duration=0.1)
        if voice_path and os.path.exists(voice_path):
            kw["voice_clone_prompt"] = self._make_voice_prompt(voice_path)
        wav = self.model.generate(text=text, **kw)[0]
        out = os.path.join(self.output_dir, output_filename)
        sf.write(out, self._to_numpy(wav), self.model.sampling_rate)
        return out

    def _normalize_numbers_for_tts(self, text):
        """Rewrite symbols OmniVoice reads poorly into spoken words (English)."""
        def _money_repl(m):
            num, scale = m.group(1), m.group(2) or ''
            return f'{num} {scale} dollars' if scale else f'{num} dollars'

        text = re.sub(r'\$(\d[\d,]*(?:\.\d+)?)(?:\s*(billion|million|trillion))?', _money_repl, text)
        text = re.sub(r'(\d[\d,]*(?:\.\d+)?)\s*%', r'\1 percent', text)
        text = text.replace('&', ' and ')
        return text

    def _split_sentences(self, text):
        """
        Split text into sentences. Periods inside abbreviations (Mr., Dr., U.S.,
        p., etc.), single-letter initials and decimal numbers (3.5) are NOT
        treated as boundaries. Closing quotes directly after sentence-ending
        punctuation are absorbed so `"No."` stays one sentence. CJK/Arabic/
        Devanagari sentence marks are recognised too.
        """
        sentences = []
        current = []
        i, n = 0, len(text)
        while i < n:
            ch = text[i]
            if not current and sentences and ch in '.!?,;:)]}”’\'"。！？':
                sentences[-1] += ch
                i += 1
                continue
            current.append(ch)
            if ch in self._SENTENCE_END:
                if ch == ';' and self._is_english():
                    i += 1  # keep semicolons inside English sentences
                    continue
                if ch == '.':
                    prev_digit = i > 0 and text[i - 1].isdigit()
                    next_digit = i + 1 < n and text[i + 1].isdigit()
                    if prev_digit and next_digit:
                        i += 1
                        continue
                    if self._period_is_abbreviation(''.join(current)):
                        i += 1
                        continue
                j = i + 1
                while j < n and text[j] in self._CLOSING:
                    current.append(text[j])
                    j += 1
                sentences.append(''.join(current))
                current = []
                i = j
                continue
            i += 1
        if current:
            sentences.append(''.join(current))
        return sentences

    def _period_is_abbreviation(self, text_up_to_dot):
        """True when the '.' just seen belongs to an abbreviation/initial."""
        m = re.search(r'(\S+)$', text_up_to_dot)
        token = m.group(1) if m else ''
        base = token.rstrip('.,;:').lower()
        if base in self._ABBREVIATION_TOKENS:
            return True
        return bool(re.fullmatch(r'[a-z]', base))

    def _plan_chunks(self, text, max_chars=None):
        """
        Split text into sentence-aligned chunks of at most max_chars and return
        [(chunk_text, pause_after_ms), ...].

        Paragraph breaks are kept: a chunk prefers to end at a paragraph end
        once it is reasonably full, and gets a longer pause after it when it
        does. Mid-sentence breaks only happen for sentences longer than
        max_chars (at a comma or similar if possible). Chunks stay below
        OmniVoice's ~30 s internal re-split threshold so each chunk renders
        as one continuous piece.
        """
        if max_chars is None:
            max_chars = self.chunk_size
        text = text.replace('\r', '')
        paragraphs = [re.sub(r'\s+', ' ', p).strip() for p in re.split(r'\n\s*\n', text)]
        # Single newlines inside a "paragraph" are usually hard-wrapped lines.
        paragraphs = [p for p in paragraphs if p and re.search(r'\w', p)]

        sep = '' if paragraphs and _NO_SPACE_SCRIPTS.search(''.join(paragraphs[:3])) else ' '
        plan = []
        curr = ""
        curr_ends_paragraph = False

        def flush(pause):
            nonlocal curr, curr_ends_paragraph
            if curr.strip():
                plan.append((curr.strip(), self.PARAGRAPH_PAUSE_MS if curr_ends_paragraph else pause))
            curr = ""
            curr_ends_paragraph = False

        for p_idx, para in enumerate(paragraphs):
            pieces = []
            for s in self._split_sentences(para):
                s = s.strip()
                if not s:
                    continue
                if len(s) > max_chars:
                    pieces.extend(self._split_long_sentence(s, max_chars, sep))
                else:
                    pieces.append(s)
            for s in pieces:
                if curr and len(curr) + len(sep) + len(s) > max_chars:
                    flush(self.SENTENCE_PAUSE_MS)
                curr = f"{curr}{sep}{s}" if curr else s
                curr_ends_paragraph = False
            # End of paragraph: close the chunk if it is reasonably full,
            # otherwise let the next paragraph join it (avoids tiny chunks,
            # which OmniVoice renders less reliably).
            curr_ends_paragraph = bool(curr)
            if len(curr) >= 0.6 * max_chars or p_idx == len(paragraphs) - 1:
                flush(self.PARAGRAPH_PAUSE_MS)
        flush(self.PARAGRAPH_PAUSE_MS)
        return plan

    def _split_long_sentence(self, s, max_chars, sep):
        """Break an over-long sentence at clause punctuation, then words."""
        parts, out = re.split(r'(?<=[,;:—–)])\s+', s), []
        curr = ""
        for part in parts:
            if len(part) > max_chars:
                words = part.split(' ') if sep else list(part)
                for w in words:
                    if curr and len(curr) + len(sep) + len(w) > max_chars:
                        out.append(curr)
                        curr = ""
                    curr = f"{curr}{sep}{w}" if curr else w
                continue
            if curr and len(curr) + 1 + len(part) > max_chars:
                out.append(curr)
                curr = ""
            curr = f"{curr} {part}" if curr else part
        if curr:
            out.append(curr)
        return out

    def _chunk_text(self, text, max_chars=None):
        """Backward-compatible: chunk texts only."""
        return [c for c, _ in self._plan_chunks(text, max_chars)]


    def _create_m4b_with_chapters(self, chapter_audio_files, chapters_info, output_path, book_title=None, artist=None):
        try:
            concat_file = os.path.join(self.temp_dir, "concat_list.txt")
            with open(concat_file, 'w', encoding='utf-8') as f:
                for audio_file in chapter_audio_files:
                    safe_path = audio_file.replace('\\', '/').replace("'", "'\\''")
                    f.write(f"file '{safe_path}'\n")

            updated_chapters_info = []
            cumulative_ms = 0
            for f, c in zip(chapter_audio_files, chapters_info):
                dur = int(round(sf.info(f).duration * 1000))
                updated_chapters_info.append({'title': c['title'], 'start_ms': cumulative_ms, 'end_ms': cumulative_ms + dur})
                cumulative_ms += dur

            metadata_file = os.path.join(self.temp_dir, "ffmetadata.txt")
            with open(metadata_file, 'w', encoding='utf-8') as f:
                f.write(self._generate_ffmetadata(updated_chapters_info, book_title=book_title, artist=artist))

            cmd = ['ffmpeg', '-f', 'concat', '-safe', '0', '-i', concat_file, '-i', metadata_file,
                   '-map_metadata', '1', '-map', '0:a', '-af', self.LOUDNORM, '-ar', str(self.model.sampling_rate),
                   '-c:a', 'aac', '-b:a', '64k', '-y', output_path]

            process = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
            if process.returncode != 0:
                self.log(f"FFMPEG Error Output:\n{process.stderr}")
                raise RuntimeError("FFMPEG failed to stitch audiobook")

            return output_path
        except Exception as e:
            self.log(f"FFMPEG Error: {e}")
            raise

    def _generate_ffmetadata(self, chapters_info, book_title=None, artist=None):
        def escape_metadata(value):
            if not value:
                return ""
            value = str(value).replace('\\', '\\\\').replace('=', '\\=').replace(';', '\\;').replace('#', '\\#')
            return value

        lines = [";FFMETADATA1"]
        if book_title:
            lines.append(f"title={escape_metadata(book_title)}")
        if artist:
            lines.append(f"artist={escape_metadata(artist)}")
        lines.append("")
        for i, chapter in enumerate(chapters_info):
            lines.append("[CHAPTER]")
            lines.append("TIMEBASE=1/1000")
            lines.append(f"START={chapter['start_ms']}")
            end = chapter['end_ms'] if 'end_ms' in chapter else (
                chapters_info[i + 1]['start_ms'] if i + 1 < len(chapters_info) else chapter['start_ms'] + 1000
            )
            lines.append(f"END={end}")
            lines.append(f"title={escape_metadata(chapter['title'])}")
            lines.append("")
        return "\n".join(lines)

    # -------------------------------------------------------------------
    # Text Extraction (EPUB / PDF)
    # -------------------------------------------------------------------

    def _extract_text_from_epub(self, epub_path):
        import ebooklib
        from ebooklib import epub
        from bs4 import BeautifulSoup
        import html
        import re
        book = epub.read_epub(epub_path)
        full_text = []
        skip_keywords = ['toc', 'copyright', 'cover', 'title', 'contents', 'dedication', 'foreword']
        for item in book.get_items():
            if item.get_type() == ebooklib.ITEM_DOCUMENT:
                item_name = item.get_name().lower()
                if any(keyword in item_name for keyword in skip_keywords):
                    continue
                content = item.get_content()
                soup = BeautifulSoup(content, 'html.parser')
                for tag in soup.find_all(['sup', 'sub', 'script', 'style']):
                    tag.decompose()
                for tag in soup.find_all(['p', 'div', 'br']):
                    tag.append('\n')
                text = soup.get_text(separator=' ')
                text = html.unescape(text)
                lines = [re.sub(r'\s+', ' ', line).strip() for line in text.splitlines() if line.strip()]
                text = '\n\n'.join(lines)
                text = re.sub(r'\n{3,}', '\n\n', text)
                if text.strip():
                    full_text.append(text)
        return self._skip_front_matter(self._sanitize_text_for_tts("\n\n".join(full_text)))

    def _extract_text_from_pdf(self, pdf_path):
        from PyPDF2 import PdfReader
        import re
        reader = PdfReader(pdf_path)
        full_text = []
        for page in reader.pages:
            text = page.extract_text()
            if text.strip():
                lines = [re.sub(r'\s+', ' ', line).strip() for line in text.splitlines() if line.strip()]
                text = '\n\n'.join(lines)
                full_text.append(re.sub(r'\n{3,}', '\n\n', text))
        return self._skip_front_matter(self._sanitize_text_for_tts("\n\n".join(full_text)))

    def _skip_front_matter(self, text):
        import re
        lines = text.split('\n')
        filtered = []
        consecutive_nums = 0
        for i, line in enumerate(lines):
            s = line.strip()
            is_num = bool(re.match(r'^[0-9]+$', s)) or bool(re.match(r'^[ivxlcdmIVXLCDM]+$', s))
            if is_num and len(s) <= 4:
                consecutive_nums += 1
                continue
            if consecutive_nums > 0 and consecutive_nums < 5:
                consecutive_nums = 0
            if i < 100:
                if any(re.match(p, s, re.IGNORECASE) for p in [r'^Contents$', r'^Cover$', r'^Title Page$', r'^Copyright$']):
                    continue
            filtered.append(line)
        return '\n'.join(filtered)

    def _extract_chapters_from_epub(self, epub_path):
        import ebooklib
        from ebooklib import epub
        from bs4 import BeautifulSoup
        import html
        try:
            book = epub.read_epub(epub_path)
            chapters = []
            spine_items = [book.get_item_with_id(item_id) for item_id, _ in book.spine]
            for item in spine_items:
                if item and item.get_type() == ebooklib.ITEM_DOCUMENT:
                    if any(k in item.get_name().lower() for k in ['toc', 'copyright', 'cover']):
                        continue
                    soup = BeautifulSoup(item.get_content(), 'html.parser')
                    title = soup.find(['h1', 'h2'])
                    title = title.get_text().strip() if title else f"Chapter {len(chapters) + 1}"
                    text = self._sanitize_text_for_tts(html.unescape(soup.get_text(separator=' ')))
                    if len(text) > 100:
                        chapters.append({'title': title, 'text': text})
            return chapters
        except Exception:
            return None

    def _extract_chapters_from_pdf(self, pdf_path):
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(pdf_path)
            if not reader.outline:
                return None
            chapters = []
            def extract(items):
                for item in items:
                    if isinstance(item, list):
                        extract(item)
                    else:
                        try:
                            chapters.append({'title': item.title, 'page': reader.get_destination_page_number(item)})
                        except Exception:
                            pass
            extract(reader.outline)
            return chapters
        except Exception:
            return None

    def _extract_text_for_pdf_chapter(self, reader, start_page, end_page):
        import re
        full_text = []
        for p in range(start_page, end_page):
            if p < len(reader.pages):
                text = reader.pages[p].extract_text()
                if text.strip():
                    full_text.append(text)
        return self._sanitize_text_for_tts("\n\n".join(full_text))

    def _sanitize_text_for_tts(self, text):
        import re
        text = re.sub(r'[\u200b-\u200f\ufeff]', '', text)
        text = text.replace('\u201c', '"').replace('\u201d', '"').replace('\u2018', "'").replace('\u2019', "'")
        text = text.replace('\u2014', '--').replace('\u2013', '-')
        text = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]', '', text)
        text = re.sub(r'[ \t]+', ' ', text)
        return re.sub(r'\n{3,}', '\n\n', text).strip()
