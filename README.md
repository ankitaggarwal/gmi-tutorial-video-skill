# Video Studio

> **Turn any idea into a polished, narrated explainer video without leaving Claude Code.** Describe the video,
> answer four quick questions, and Video Studio writes the script, voices it, illustrates it and renders the MP4
> on your own computer.

[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-D97757)](#-installation)
[![Built on GMI Cloud](https://img.shields.io/badge/Built%20on-GMI%20Cloud-1F6FEB)](https://www.gmicloud.ai)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)](#%EF%B8%8F-configuration--prerequisites)

![Four frames from a real Video Studio explainer](docs/example-frames.jpg)

*Frames from a real 82-second Question Brief, "Why your AI chatbot forgets what you said ten minutes ago". It was made
from one line in Claude Code and rendered in 35 seconds on a laptop, for an estimated $0.18 of GMI credits.*

Part of [gmi-builds](https://github.com/ankitaggarwal/gmi-builds), a series of 30 projects on GMI Cloud.

## ✨ Features & Components

What gets loaded into your session when the plugin is enabled:

* **Skills (`skills/`):**
  * `/video-studio:make-video <idea>`: asks the format, models, music and captions, plans the script, queues the
    video and renders it with live progress. Also runs when you just ask Claude to make a video.
  * `/video-studio:video-queue`: shows the render queue; also `cancel <id>`, `retry <id>`, `list` and `start`.
* **Subagents, hooks, MCP servers:** none. The plugin adds only the two skills above and a local Python engine
  they call.

**What a video gets:**

* **Three formats:** Question Brief (~90 s, 16:9), Explainer (~4 min, 16:9) and Vertical Short (~50 s, 9:16).
* **A scene-by-scene script** written by a GMI-hosted LLM, with headlines, numbers, lists, comparisons, charts and
  illustrations. Links in your idea are read for facts.
* **A kinetic hook** whose style is picked to fit the topic: question, stat, bold claim, myth, story or countdown.
* **Two looks:** Editorial (warm paper, bold type, yellow highlighter, line-art illustrations) or Cinematic
  (full-screen AI imagery under the same typography).
* **Voice-over, images and optional AI motion** from GMI models, with automatic fallback if a provider fails.
* **Optional background music**, composed locally to match the mood and lowered under the voice.
* **Optional captions** with the current word highlighted.
* **Local rendering:** frames are drawn on your computer and encoded with ffmpeg, using the NVIDIA GPU when
  available. Videos render one at a time, oldest first.

---

## 🧭 Architecture

Claude Code is only the front desk: it asks the questions and shows progress. The work is done by a small Python
engine on your computer, which calls GMI Cloud for the script, voice and images and renders the video locally.

```mermaid
flowchart LR
    U(["You, in Claude Code"]) --> S["make-video skill<br/>4 questions + plan"]
    S -->|"vs.py plan"| P["planner.py"]
    P -->|"idea to scene-by-scene script"| LLM["GMI Cloud LLM"]
    S -->|"vs.py worker"| Q[("Render queue<br/>SQLite")]
    Q --> J["pipeline.py"]
    J -->|"voice-over"| V["GMI Cloud TTS"]
    J -->|"illustrations"| I["GMI Cloud image model"]
    J -->|"optional"| M["GMI Cloud image-to-video"]
    J --> R["renderer.py + ffmpeg<br/>frames drawn locally"]
    R --> O[/"MP4 + thumbnail<br/>+ YouTube text"/]
```

1. **Plan.** `planner.py` sends your idea to a GMI-hosted LLM and gets back a script: a hook, then scenes, each
   with a layout (headline, numbers, list, comparison, chart or illustration) and the words to say.
2. **Queue.** The plan is saved in a local SQLite queue, so videos render one at a time and survive a restart.
3. **Media.** `pipeline.py` makes the voice-over first, scene by scene, so every scene lasts exactly as long as
   its narration. Then it draws the illustrations, four at a time, and optionally turns some of them into short
   AI motion clips. If a provider fails, it falls back to a backup voice or model.
4. **Render.** `renderer.py` draws every frame on your computer and `ffmpeg` encodes it, with music and
   captions mixed in. Nothing is rendered in the cloud, which keeps the cost to the model calls.

---

## 📦 Installation

### Option 1: Via Claude Code Marketplace (Recommended)

Run these commands inside an interactive Claude Code session:

```bash
/plugin marketplace add ankitaggarwal/gmi-tutorial-video-skill
/plugin install video-studio@video-studio
```

### Option 2: Local / Manual Load

Clone the repository and point Claude Code to the plugin directory:

```bash
git clone https://github.com/ankitaggarwal/gmi-tutorial-video-skill.git
claude --plugin-dir ./gmi-tutorial-video-skill
```

On first use, the plugin creates its own Python environment in `~/.video-studio` (1-3 minutes, once).

---

## ⚙️ Configuration & Prerequisites

* **API key:** set `GMI_API_KEY` (from [GMI Cloud](https://www.gmicloud.ai)) in your environment, e.g. in
  `~/.zshrc` / `~/.bashrc`, or in the `env` block of your Claude Code `settings.json`.
* **Dependencies:** Python 3.10 or newer on your `PATH`. Everything else (ffmpeg, Python packages) is installed
  automatically into the plugin's own environment.
  * **On a Mac**, the built-in `python3` is often 3.9, which is too old. Install a newer one with `brew install python`
    (or from [python.org](https://www.python.org/downloads/)), then check that `python3 --version` shows 3.10+.
* **GPU (optional):** an NVIDIA GPU speeds up encoding; any computer works.
* **Scope:** works in the **Claude Code CLI**, **VS Code** and the **Desktop app**. Videos render on your own
  computer, so it is not meant for browser-based `claude.ai/code` sessions.

Optional settings:

| Variable | Purpose |
|---|---|
| `BRAINTRUST_API_KEY`, `BRAINTRUST_PROJECT` | Load the versioned planner prompt from Braintrust (falls back to `prompts/`) |
| `PLANNER_PROMPT_VERSION` | Pin a specific prompt version (default: latest) |
| `BRAND_NAME`, `BRAND_DOMAIN` | Name and website shown on the videos |
| `VSTUDIO_OUTPUT_DIR` | Where finished videos are saved (default `~/VideoStudio`) |

**Cost:** each video uses your GMI credits, typically $0.05-$1 depending on the models chosen. Claude shows an
estimate before rendering. Music and Edge TTS voices are free.

---

## 🎓 Tutorial: your first video in 5 minutes

1. **Install** the plugin (see above) and set `GMI_API_KEY`. Restart Claude Code so it picks up the key.
2. **Ask for a video** in one line:

   ```text
   /video-studio:make-video Why does your AI chatbot forget what you told it ten minutes ago?
   ```

3. **Answer the four questions.** For a first try pick *Question Brief*, *Balanced*, *Built-in* music and
   captions *On*.
4. **Read the plan.** Claude shows the title, the hook, the numbered scenes and a cost estimate, and queues
   the video.
5. **Wait 1-3 minutes.** Progress shows in the chat: voice, images, frames, encoding. The very first run also
   spends 1-3 minutes setting up its Python environment.
6. **Open the folder.** `~/VideoStudio` now has the MP4, a thumbnail and a text file with a YouTube title,
   description and tags.

That example produced the video in the frames above: 10 scenes, 82 seconds, 1080p, rendered in 35 seconds on a
laptop, estimated at $0.18 of GMI credits.

---

## 🚀 Usage Examples

### 1. Triggering via Slash Command

```text
/video-studio:make-video Why does sourdough rise without packet yeast?
```

### 2. Natural Language Routing

> *"Make a 4-minute explainer about how the Roman aqueducts worked."*

> *"Use Video Studio to make a vertical short on the 50/30/20 budgeting rule, with captions."*

> *"What's in my video queue?"*

**What happens:**

1. Claude asks four questions with buttons: **Format**, **Models** (Balanced, Fast & cheap, Premium or Custom),
   **Music** (none or built-in) and **Captions** (on or off).
2. It shows the plan: title, opening hook, estimated length and cost, models, and a numbered scene outline.
3. The video is queued and renders on your computer, with progress updates in the chat (voice, images, frames,
   encoding).

**Expected output:** a folder in `~/VideoStudio` containing:

* the finished **MP4** (1080p, 30 fps),
* a **thumbnail** image,
* a ready-to-paste **YouTube title, description and tags**.

A Question Brief typically renders in 1-3 minutes, depending on your computer and whether AI motion is used.

---

## 📂 Repository Structure

```text
gmi-tutorial-video-skill/
├── .claude-plugin/
│   ├── plugin.json            # Plugin manifest & metadata
│   └── marketplace.json       # Marketplace entry for /plugin install
├── skills/
│   ├── make-video/
│   │   └── SKILL.md           # Asks the questions, plans, queues, reports progress
│   └── video-queue/
│       └── SKILL.md           # Shows and manages the render queue
├── vs.py                      # Launcher: sets up the private Python environment
├── vstudio.py                 # Engine commands: doctor, options, plan, worker, status, cancel, retry
├── videostudio/
│   ├── planner.py             # Idea → scene-by-scene script (GMI LLM)
│   ├── prompts.py             # Loads the versioned planner prompt
│   ├── pipeline.py            # Runs a job: voice, images, motion, render
│   ├── tts.py, gmi.py         # Voice-over and GMI Cloud API calls
│   ├── scenes.py, design.py   # Scene layouts, hook styles, captions, typography
│   ├── renderer.py, media.py  # Parallel frame rendering and ffmpeg encoding
│   ├── music.py               # Built-in background music
│   ├── db.py                  # Local render queue (SQLite)
│   └── config.py              # Formats, model options and presets
├── prompts/
│   └── video_planner.json     # Planner prompt (also versioned in Braintrust)
├── scripts/
│   └── push_prompts.py        # Publishes prompt changes to Braintrust
├── assets/fonts/              # Fonts used in the videos
├── requirements.txt
└── README.md
```

## License

Code: MIT, see [LICENSE](LICENSE). Fonts in `assets/fonts/` keep their own SIL Open Font License, included next to each font.
