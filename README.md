# VOX-1 Audiobook Maker

GPU-accelerated audiobook generator using **OmniVoice** TTS. Create professional audiobooks with voice design, voice cloning, batch rendering, and automatic chapter management from EPUB/PDF.

![VOX-1 Interface](Github_Screenshot.png)

---

## 📢 Important Update for Existing Users

**VOX-1 has migrated from Qwen3-TTS to OmniVoice as its TTS engine.**

Previous versions used Qwen3-TTS, which suffered from a known upstream issue — deterministic audio looping during long-form generation, where the model would repeat a segment indefinitely at specific text positions ([QwenLM/Qwen3-TTS#258](https://github.com/QwenLM/Qwen3-TTS/issues/258)). Various workarounds (sampling parameter tuning, chunking adjustments) provided only partial relief.

**OmniVoice** solves this at the architecture level. It is a **non-autoregressive diffusion model** — it generates all audio tokens in parallel through iterative refinement. There is no token-level loop, no CUDA graph capture delay, and no model swapping between voice design, cloning, and rendering. Long-form rendering runs at roughly 14× real-time on an RTX 4070 Ti with the default settings (a 10-hour book in ~45 minutes), and the looping bug simply does not exist.

If you tried VOX-1 before and encountered looping or quality issues, those are resolved. You may want to re-clone or `git pull` to get the latest version.

---

## 🚀 Quick Start

### Prerequisites

- **Windows 10/11** 64-bit
- **NVIDIA GPU** with 8GB+ VRAM (12GB recommended, RTX 4070 Ti tested)
- **Python 3.12** — install via [scoop](https://scoop.sh/) (`scoop install python@3.12`) or [python.org](https://www.python.org/downloads/release/python-31210/)
- **FFmpeg** — [download](https://ffmpeg.org/download.html) and add to PATH, or use bundled `ffmpeg_bundle/ffmpeg.exe`
- **CUDA 12.8** compatible drivers

### Install & Run

```bash
git clone https://github.com/marcusau2/VOX-1-Audiobook-Maker.git
cd VOX-1-Audiobook-Maker
pip install -r requirements.txt
python app.py
```

Or double-click `RUN-VOX-1.bat`. The launcher picks the first Python on your machine that has OmniVoice 0.2+ installed (`.venv`, portable `system_python`, scoop or python.org Python 3.12, then `py`/`python`), so a stale interpreter is never used by accident.

### First Run

On first launch, the OmniVoice model (~3.5 GB) downloads automatically from HuggingFace to the `models/` directory. **This is a one-time download** — subsequent launches load instantly from the local cache with no network access, and the app reports `OmniVoice model found in local cache`.

The app disables HuggingFace's experimental Xet storage backend (which could re-download blobs on every start) so that downloaded models persist and are reused across launches.

---

## 🎙️ Voice Design

Create voices from text descriptions using comma-separated attributes. No audio samples required.

### Attribute Reference

| Category | Valid Values |
|----------|-------------|
| **Gender** | `male`, `female` |
| **Age** | `child`, `teenager`, `young adult`, `middle-aged`, `elderly` |
| **Pitch** | `very low pitch`, `low pitch`, `moderate pitch`, `high pitch`, `very high pitch` |
| **Style** | `whisper` |
| **Accent** | `american accent`, `british accent`, `australian accent`, `canadian accent`, `indian accent`, `chinese accent`, `japanese accent`, `korean accent`, `portuguese accent`, `russian accent` |

### Usage

In the **Voice Lab** tab, pick attributes from the Gender / Age / Pitch / Accent dropdowns (plus the Whisper toggle). The app builds the comma-separated attribute string for you; you can also edit it directly:

| Example | Result |
|---------|--------|
| `female, british accent` | Female narrator with British English |
| `male, low pitch, american accent` | Deep male American voice |
| `elderly, whisper` | Quiet, aged whisper |
| `female, young adult, high pitch` | Bright young female voice |

**Note:** Attributes must use the exact tokens above. Natural language descriptions like "a deep soothing voice" are not supported by OmniVoice's attribute system — the valid options are shown directly in the app for reference.

### Voice Cloning

To clone an existing voice:
1. Switch to **Clone a voice** in the Voice Lab tab
2. Load a reference audio file (WAV or MP3). Any length works: **Smart Import** picks a clean 4–10 s stretch that starts and ends on a pause
3. Enter preview text and click **Generate Preview**
4. The model auto-transcribes the reference — no manual transcription needed

**Why the clip matters:** a reference cut mid-word makes the transcript and audio disagree, which shows up as garbled words at chunk starts. Its length also sets render speed: every chunk re-reads the reference, so a ~7 s clip renders about 1.5× faster than a 15 s one. Voices longer than ~11 s are trimmed automatically at render time.

---

## 📖 Usage

### Step 1: Create a Voice (Voice Lab tab)
- **Design a voice** — Pick attributes, enter preview text, click **Generate Preview**
- **Clone a voice** — Select reference audio file, enter preview text, click **Generate Preview**
- Click **Save as Master Voice** when satisfied

### Step 2: Load Your Book
- **BookSmith tab** — Open an EPUB or PDF, tick/untick chapters (☐ column), select a chapter to edit its title and text, then **Send to Studio**. The footer shows the selected word count and estimated audio length
- **Studio tab** — Load TXT files or JSON manifests directly

### Step 3: Render (Studio tab)
- Load your Master Voice (if not already loaded)
- Load your book
- Click **Render Audiobook**. Progress shows % and time remaining
- **Stopped or crashed renders resume automatically** — every finished chunk is cached, so rendering the same book again (same voice and settings) picks up where it left off

### Language

Set the book's language in **Settings → Language** (default: English). OmniVoice supports 600+ languages: pick a common one from the list or type any name or ISO code (`Swahili`, `sw`). English-specific text clean-up (`$`, `%`, `&`) runs only for English; sentence splitting understands CJK, Arabic and Devanagari punctuation.

### Quality check

On by default (**Settings → Quality check**). Each chunk is checked for odd speaking speed (rushed, stretched or silent output) and, for the ~100 languages Whisper supports, transcribed to catch missing or garbled words. Bad chunks are re-rendered up to twice; if every attempt fails, the best one is kept and logged. Adds roughly 10–20% to render time.

### Pronunciation dictionary

**Settings → Pronunciation Dictionary** fixes names and words the narrator gets wrong. Each entry is a word and how to say it:

| Form | Example | Notes |
|------|---------|-------|
| CMU phonemes in brackets | `Acheson` → `[AE1 CH AH0 S AH0 N]` | Most reliable (English). Vowels need a stress digit: 1 = stressed, 0 = unstressed, 2 = secondary |
| "Sounds like" spelling | `Acheson` → `Atcheson` | Easiest, works in any language. Avoid hyphens |

Press **▶ Test** to hear an entry in your narrator's voice before rendering. Matching is whole-word and case-insensitive, covers possessives (`Acheson's`), and longer entries win (`Achesonians` is matched before `Acheson`, so give derived words their own entry). Changing an entry re-renders only the chunks that contain it.

Measured on 20 renders of a 400-character passage containing "Acheson" twice: plain text was mispronounced in 7/20 renders ("Ackerson", "Asherson"); with the phoneme entry 20/20 were correct, and with the respelling 19/20.

| Book Type | Output |
|-----------|--------|
| Plain text (.txt) | Single MP3 file |
| JSON manifest (.json) | M4B with chapter markers |
| EPUB/PDF (via BookSmith) | M4B with chapter markers |

---

## ⚙️ Performance & Advanced Settings

OmniVoice is a diffusion model — non-autoregressive, no looping, no CUDA graph warmup needed.

| Setting | Range | Default | Description |
|---------|-------|---------|-------------|
| Language | 600+ | English | Language of the book text |
| Quality Check | on/off | on | Re-render garbled chunks automatically |
| Batch Size | 1–16 | 2 | Text chunks processed at once. **Bigger is not faster** (see below) |
| Chunk Size | 150–450 | 400 | Max characters per segment; capped below OmniVoice's ~30 s internal re-split |
| Guidance Scale | 1.0–4.0 | 2.0 | How closely generated speech matches the reference |
| Diffusion Steps | 8–64 | 32 | Render time scales with steps; 24 ≈ 1.3× faster, 16 ≈ 2× faster |

All settings apply instantly — no model reload required.

### Expected Performance

Measured on an RTX 4070 Ti (12 GB) with the same ~6 minutes of narration, generation time only:

| Setup | Speed | 10-hour book |
|-------|-------|--------------|
| Old defaults (15 s reference, 250-char chunks, batch 10, 32 steps) | 6.2× real-time | ~1 h 36 min |
| **New defaults** (~7 s reference, 400-char chunks, batch 2, 32 steps) | **14× real-time** | **~43 min** |
| New defaults + 24 steps | ~16× real-time | ~37 min |
| New defaults + 16 steps | ~20×+ real-time | ~30 min |

Word accuracy (checked with Whisper) was the same (~1% word error, mostly spelling differences like "everyone"/"every one") across all of these. Whether fewer steps sounds different is worth checking by ear on your voice.

Why batch 1–2 wins: each 400-character chunk already keeps the GPU busy, so bigger batches only add padding and memory pressure. On Windows a nearly full GPU doesn't raise out-of-memory — it silently spills into system RAM and gets several times slower. Close other GPU-heavy programs while rendering. A 24 GB card (e.g. RTX 4090) should run roughly 1.5–2× faster than the numbers above (estimate, not measured).

---

## 📁 Project Structure

```
VOX-1-Audiobook-Maker/
├── RUN-VOX-1.bat            # Launch app
├── Launch-Debug.bat         # Launch with debug output
├── Setup.ps1                # Dependency installer
├── app.py                   # Main GUI (CustomTkinter)
├── backend.py               # OmniVoice TTS engine + render pipeline
├── ui_theme.py              # GUI theme, smooth scrolling, chapter table
├── find_python.bat          # Launcher helper: picks a working Python
├── check_env.py             # Checks an interpreter has OmniVoice 0.2+
├── requirements.txt         # Python dependencies
├── booksmith_module/        # EPUB/PDF text extraction
├── docs/
│   ├── USER_GUIDE.md        # Full user manual
│   └── MANUAL_INSTALL.md    # Advanced install guide
├── models/                  # AI model cache (auto-downloaded)
├── Output/                  # Generated audiobooks
├── temp_work/               # Temporary rendering files
└── ffmpeg_bundle/           # Bundled FFmpeg
```

---

## 🔄 Updating

```bash
git pull
pip install -r requirements.txt
```

Your settings and generated audiobooks are preserved across updates.

---

## 💻 System Requirements

- **OS:** Windows 10/11 64-bit
- **GPU:** NVIDIA with 8GB+ VRAM (12GB recommended)
- **CUDA:** 12.8 compatible drivers
- **Python:** 3.12
- **Storage:** ~5 GB (app + models + dependencies)
- **Internet:** Required for first-time model download only

---

## 🛠️ Tech Stack

- **TTS:** [OmniVoice](https://github.com/k2-fsa/OmniVoice) — single unified model for design, cloning, and rendering
- **GUI:** [CustomTkinter](https://customtkinter.tomschimansky.com/)
- **ML:** PyTorch 2.8 + CUDA 12.8
- **Audio:** FFmpeg, pydub, soundfile
- **Text:** EbookLib, PyMuPDF, docling, BeautifulSoup

---

## 📄 License

Apache License 2.0

---

**Last Updated:** November 2026
