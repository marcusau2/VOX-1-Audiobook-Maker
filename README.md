# VOX-1 Audiobook Maker

GPU-accelerated audiobook generator using **OmniVoice** TTS. Turn EPUB, PDF or text into a chaptered M4B audiobook with a designed or cloned narrator voice — in 600+ languages, at roughly 14× real-time on a 12 GB consumer GPU.

![VOX-1 Interface](Github_Screenshot.png)

---

## ✨ What's New in v2.2.0

**Faster** — about **2.3× faster at the same quality** (6.2× → 14× real-time on an RTX 4070 Ti; a 10-hour book in ~45 minutes instead of ~1 h 36 min). See [Performance](#️-performance--settings).

**More stable output**
- **Smart Import** picks a clean 4–10 s voice clip that starts and ends on a pause (the old 15 s window often cut words in half, causing garbled chunk starts)
- **Quality check** listens to every chunk with Whisper and re-renders garbled or oddly paced ones
- No more silently dropped text: failed batches are retried, and out-of-memory lowers the batch size automatically
- **Resumable renders** — stop or crash, render again, and it picks up where it left off
- Paragraph-aware pauses (longer between paragraphs than sentences)
- **Loudness normalization** to audiobook levels (−19 LUFS, peaks under −3 dB)
- Launchers only use a Python that actually has OmniVoice 0.2+ (an old bundled interpreter could silently ignore newer settings)

**New features**
- **Language setting** — English by default, any of OmniVoice's 600+ languages
- **Pronunciation dictionary** — fix names the narrator gets wrong, with a ▶ Test button
- **Voice design dropdowns** instead of typing attributes

**Redesigned interface**
- New theme, smooth scrolling, progress with time remaining
- BookSmith chapter list is a fast native table (hundreds of chapters scroll smoothly)
- **Adapts to any screen and Windows scaling** (tested down to 4K at 300%): tabs live in the header, the activity log collapses, BookSmith stacks its panels on narrow windows, and the list/editor divider is draggable

---

## 🚀 Quick Start

### Prerequisites

- **Windows 10/11** 64-bit
- **NVIDIA GPU** with 8 GB+ VRAM (12 GB recommended, RTX 4070 Ti tested)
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

Or double-click `RUN-VOX-1.bat`. The launcher uses the first Python on your machine that has OmniVoice 0.2+ installed (`.venv`, portable `system_python`, scoop or python.org Python 3.12, then `py`/`python`), so a stale interpreter is never used by accident. `Launch-Debug.bat` does the same and prints the Python, torch, CUDA and OmniVoice versions.

### First Run

On first launch, the OmniVoice model (~3.5 GB) downloads automatically from HuggingFace to the `models/` directory. **This is a one-time download** — later launches load from the local cache with no network access.

---

## 📖 Making an Audiobook

### Step 1 — Create a narrator voice (Voice Lab)

**Design a voice:** pick Gender / Age / Pitch / Accent from the dropdowns (plus an optional Whisper style). The app builds OmniVoice's attribute string, which you can also edit directly:

| Category | Valid Values |
|----------|-------------|
| **Gender** | `male`, `female` |
| **Age** | `child`, `teenager`, `young adult`, `middle-aged`, `elderly` |
| **Pitch** | `very low pitch`, `low pitch`, `moderate pitch`, `high pitch`, `very high pitch` |
| **Style** | `whisper` |
| **Accent** | `american accent`, `british accent`, `australian accent`, `canadian accent`, `indian accent`, `chinese accent`, `japanese accent`, `korean accent`, `portuguese accent`, `russian accent` |

OmniVoice only understands these exact attributes — free-form descriptions like "a deep soothing voice" are not supported.

**Clone a voice:** load any WAV/MP3 recording. **Smart Import** selects a clean 4–10 s stretch that begins and ends on a pause, and the model transcribes it automatically.

> **Why the clip matters:** a reference cut mid-word makes the transcript and audio disagree, which shows up as garbled words at chunk starts. Its length also sets render speed — every chunk re-reads the reference, so a ~7 s clip renders about 1.5× faster than a 15 s one. Voices longer than ~11 s are trimmed automatically at render time.

Click **Generate Preview**, listen, then **Save as Master Voice**.

### Step 2 — Prepare the book (BookSmith)

Open an EPUB or PDF. Each detected chapter appears in the table:
- Click **☐** to include or exclude a chapter (**All** / **None** in the toolbar)
- Select a chapter to edit its title and text on the right, then **Save**
- The table footer shows the selected word count and estimated audio length

**Tip:** untick back matter such as *Notes*, *Bibliography*, *References* and *Index*. Citations and URLs can't be narrated well, and commercial audiobooks leave them out.

Click **Send to Studio →** when ready. (You can also load a `.txt` or `.json` manifest directly in the Studio.)

### Step 3 — Render (Studio)

1. Confirm the narrator voice and the book are loaded
2. Optionally add **background music** (see below)
3. Click **Render Audiobook** — progress shows % done and time remaining

| Book source | Output |
|-----------|--------|
| Plain text (.txt) | Single MP3 file |
| JSON manifest (.json) | M4B with chapter markers |
| EPUB/PDF (via BookSmith) | M4B with chapter markers |

Output is saved under `Output/<Book Title>/` and loudness-normalized to −19 LUFS (peaks under −3 dB), in line with common audiobook standards.

**Stopped or crashed renders resume automatically.** Every finished chunk is cached, so rendering the same book again with the same voice and settings picks up where it left off.

### Background Music (Studio, experimental)

- Tick **Mix background music under the narration** and add one or more music files (MP3/WAV/FLAC/OGG/M4A)
- **Cycle through tracks** — tracks play in order (or randomly, with no immediate repeats) and continue across the book
- **Choose per chapter** — pick a track for each chapter in BookSmith's 🎵 column
- Adjust music volume (default −25 dB) and the crossfade between tracks / chapter fade in and out
- Music is mixed beneath the narration and baked into the final export

---

## 🌐 Language

**Settings → Language** (default: English). Pick a common language from the list or type any OmniVoice language name or ISO code (`Swahili`, `sw`). Setting the language explicitly gives better pronunciation than Auto-detect. English-specific text clean-up (`$`, `%`, `&`) only runs for English, and sentence splitting understands CJK, Arabic and Devanagari punctuation.

---

## ✅ Quality Check

On by default (**Settings → Quality check**). Each rendered chunk is checked for:
- **Speaking rate** — rushed, stretched, truncated or silent output, compared with the rest of the book
- **Accuracy** — for the ~100 languages Whisper supports, the chunk is transcribed and compared with the text

Chunks with more than 25% of words wrong (or an abnormal pace) are re-rendered up to twice; if every attempt fails, the best one is kept and logged with `! Kept best of 3 attempts`. Adds roughly 10–20% to render time.

Occasional flags on normal prose are expected: very short chunks (headings), unusual names that Whisper spells differently, and spelling variants can trip the check even when the audio is fine. Recurring mispronounced names are best fixed with the pronunciation dictionary.

---

## 🗣️ Pronunciation Dictionary

**Settings → Pronunciation Dictionary** fixes names and words the narrator gets wrong. Each entry is a word and how to say it:

| Form | Example | Notes |
|------|---------|-------|
| CMU phonemes in brackets | `Acheson` → `[AE1 CH AH0 S AH0 N]` | Most reliable (English). Vowels need a stress digit: 1 = stressed, 0 = unstressed, 2 = secondary |
| "Sounds like" spelling | `Acheson` → `Atcheson` | Easiest, works in any language. Avoid hyphens |

Press **▶ Test** to hear an entry in your narrator's voice before rendering. Matching is whole-word and case-insensitive and covers possessives (`Acheson's`). Longer entries win, so derived words (`Achesonians`) need their own entry. Changing an entry re-renders only the chunks that contain it.

Measured on 20 renders of a 400-character passage containing "Acheson" twice: plain text was mispronounced in 7/20 renders ("Ackerson", "Asherson"); with the phoneme entry 20/20 were correct, and with the respelling 19/20.

---

## ⚙️ Performance & Settings

| Setting | Range | Default | Description |
|---------|-------|---------|-------------|
| Language | 600+ | English | Language of the book text |
| Quality Check | on/off | on | Re-render garbled chunks automatically |
| Batch Size | 1–16 | 2 | Chunks processed at once. **Bigger is not faster** (see below) |
| Chunk Size | 150–450 | 400 | Max characters per segment; capped below OmniVoice's ~30 s internal re-split |
| Guidance Scale | 1.0–4.0 | 2.0 | How closely generated speech follows the reference |
| Diffusion Steps | 8–64 | 32 | Render time scales with steps; 24 ≈ 1.3× faster, 16 ≈ 2× faster |
| Speaking Speed | 0.5–2.0 | 1.0 | Narration speed multiplier |

All settings apply instantly — no model reload required.

### Measured speed

RTX 4070 Ti (12 GB), same ~6 minutes of narration, generation time only:

| Setup | Speed | 10-hour book |
|-------|-------|--------------|
| v2.1 defaults (15 s reference, 250-char chunks, batch 10, 32 steps) | 6.2× real-time | ~1 h 36 min |
| **v2.2 defaults** (~7 s reference, 400-char chunks, batch 2, 32 steps) | **14× real-time** | **~43 min** |
| v2.2 defaults + 24 steps | ~16× real-time | ~37 min |
| v2.2 defaults + 16 steps | ~20× real-time | ~30 min |

Word accuracy (checked with Whisper) was the same (~1% word error, mostly spelling differences like "everyone"/"every one") across all of these. Whether fewer steps sounds different is worth checking by ear on your voice.

**Why batch 1–2 wins:** each 400-character chunk already keeps the GPU busy, so bigger batches only add padding and memory pressure. On Windows a nearly full GPU doesn't raise out-of-memory — it silently spills into system RAM and gets several times slower. **Close other GPU-heavy programs while rendering.** A 24 GB card (e.g. RTX 4090) should run roughly 1.5–2× faster than the numbers above (estimate, not measured).

---

## 🖥️ Interface

- **Tabs** (Voice Lab · BookSmith · Studio · Settings) sit in the header bar alongside the engine status
- **Activity Log** at the bottom shows the latest message; **Show/Hide** expands it (your choice is remembered, otherwise it collapses automatically on short screens)
- The layout **adapts to any window size and Windows display scaling**: BookSmith shows the chapter list and editor side by side on wide windows and stacked on narrow ones (drag the divider to resize), and Studio and Voice Lab reflow into fewer columns
- Starts maximized on small or heavily scaled screens

---

## 🛠️ Troubleshooting

| Symptom | Fix |
|---------|-----|
| Rendering much slower than expected | Close other GPU-heavy apps; keep Batch Size at 1–2; use a 5–10 s voice clip |
| Garbled words at the start of chunks | Re-import the voice with Smart Import (the clip must not be cut mid-word) |
| A name is pronounced inconsistently | Add it to the Pronunciation Dictionary (phonemes are most reliable) |
| Many `Re-rendering chunk` messages on citations/URLs | Untick Notes / Bibliography / Index chapters in BookSmith |
| App starts the wrong Python | Run `Launch-Debug.bat` to see which interpreter and OmniVoice version it found |

---

## 🔄 Updating

```bash
git pull
pip install -r requirements.txt
```

Your settings, voices and audiobooks are preserved. When updating from v2.1, batch size and chunk size are moved to the new faster defaults once (other settings are kept).

---

## 📁 Project Structure

```
VOX-1-Audiobook-Maker/
├── RUN-VOX-1.bat            # Launch app
├── Launch-Debug.bat         # Launch with environment info
├── find_python.bat          # Launcher helper: picks a working Python
├── check_env.py             # Checks an interpreter has OmniVoice 0.2+
├── Setup.ps1                # Dependency installer
├── app.py                   # GUI (CustomTkinter)
├── ui_theme.py              # Theme, smooth scrolling, tabs, chapter table
├── backend.py               # OmniVoice engine + render pipeline
├── requirements.txt         # Python dependencies
├── booksmith_module/        # EPUB/PDF text extraction
├── docs/                    # User guide and manual install guide
├── models/                  # AI model cache (auto-downloaded)
├── Output/                  # Generated audiobooks
├── temp_work/               # Render cache (enables resume)
└── ffmpeg_bundle/           # Bundled FFmpeg
```

---

## 💻 System Requirements

- **OS:** Windows 10/11 64-bit
- **GPU:** NVIDIA with 8 GB+ VRAM (12 GB recommended)
- **CUDA:** 12.8 compatible drivers
- **Python:** 3.12
- **Storage:** ~5 GB (app + models + dependencies)
- **Internet:** Required for first-time model download only

---

## 🧬 Tech Stack

- **TTS:** [OmniVoice](https://github.com/k2-fsa/OmniVoice) — one model for voice design, cloning and rendering. It's a non-autoregressive diffusion model, so it doesn't suffer from the long-form looping bug that affected VOX-1's earlier Qwen3-TTS engine ([QwenLM/Qwen3-TTS#258](https://github.com/QwenLM/Qwen3-TTS/issues/258))
- **Quality check:** Whisper large-v3-turbo
- **GUI:** [CustomTkinter](https://customtkinter.tomschimansky.com/)
- **ML:** PyTorch 2.8 + CUDA 12.8
- **Audio:** FFmpeg, pydub, soundfile
- **Text:** EbookLib, PyMuPDF, docling, BeautifulSoup

---

## 📄 License

Apache License 2.0

---

**Last Updated:** November 2026 (v2.2.0)
