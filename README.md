# LectraAI — Lecture Intelligence Platform

> **Live demo:** _<add the deployed URL here>_ (demo account: `demo@lectra.ai` / `DemoPass123!`)

LectraAI is an AI-powered lecture intelligence platform that converts long YouTube computer science lectures into structured, interactive study packs with verified timestamp grounding, practice materials, and printable A4 study guides.

---

## Key Features

- **Reliable Transcript Extraction**: Dual-method caption retrieval (yt-dlp with YouTube Transcript API fallback) with automatic spoken filler cleanup and timestamp cue markers.
- **Single-Call Grounded AI Notes**: Generates complete, highly structured study notes (overview, core concepts, diagrams, comparison tables, and mathematical formulas) using a single Gemini API call with strict transcript-grounding constraints.
- **Duration-Bounded Timestamps**: Associates lecture topics with valid timestamps bounded strictly within the video duration, allowing students to navigate directly to relevant lecture segments.
- **Automated Study Material Generation**: Builds interactive quizzes, active-recall flashcards, a 5-stage spaced-repetition revision timeline, and interview preparation questions directly from the generated notes without additional LLM calls.
- **Modern Interactive Dashboard**: Responsive React 19 frontend featuring light and dark themes, dedicated study tool workspaces, embedded lecture player, and search library.
- **Printable A4 PDF Export**: High-fidelity PDF compilation powered by headless Chromium (Playwright) for offline revision.
- **Empirical Research Backing**: Benchmarked across 7 real CS university lectures (Operating Systems, Computer Networks, DBMS, and AI) with an accompanying 6-page IEEE-format research paper.

---

## Screenshots

All screenshots are captured from the running app with the seeded demo account
(`demo@lectra.ai` / `DemoPass123!`).

| Dashboard | Library |
| :--- | :--- |
| ![Dashboard](docs/screenshots/02-dashboard.png) | ![Library](docs/screenshots/03-library.png) |

| Notes workspace | Quiz |
| :--- | :--- |
| ![Notes](docs/screenshots/04-notes.png) | ![Quiz](docs/screenshots/05-quiz.png) |

![Login](docs/screenshots/01-login.png)

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 19, Vite, Tailwind CSS, Lucide Icons, Mermaid.js, KaTeX |
| **Backend** | FastAPI, Python 3.10+, Uvicorn, SQLite3, Pydantic, httpx |
| **AI Model** | Google Gemini API (`gemini-3.6-flash`) |
| **PDF Compiler** | Playwright (Headless Chromium) |
| **Testing** | Pytest (319 automated unit and API contract tests) |

---

## Repository Structure

```text
lecture-intelligence-platform/
├── backend/                  # FastAPI backend server
│   ├── main.py               # Application entry point and API routes
│   ├── config.py             # Environment-driven configuration
│   ├── services/             # Transcript, AI notes, frames, PDF, auth, storage, email
│   ├── prompts/              # Versioned LLM prompts (smart, written, frames, extractor)
│   ├── utils/                # Study-pack assembly, timestamps, quizzes, diagrams
│   ├── scripts/              # CLI helpers (make_notes, frames_smoke, clean_db, audits)
│   ├── templates/            # HTML template used for PDF rendering
│   ├── tests/                # 319 Pytest cases (API, auth, pipeline, hardening)
│   └── output/               # Cached study packs (.json) and rendered PDFs
├── frontend/                 # React 19 + Vite web dashboard
│   ├── src/
│   │   ├── api/              # Typed fetch client and endpoints
│   │   ├── components/       # Layout, navigation and UI primitives
│   │   ├── features/         # Auth, dashboard, library, study tools, settings
│   │   ├── layouts/          # App shell
│   │   └── pages/            # Route-level screens
│   └── package.json
├── research/                 # Research artifacts and empirical evaluation
│   ├── baselines/            # Baseline implementations (extractive, naive timestamps)
│   ├── dataset/              # 7 CS lecture metadata and transcripts
│   ├── paper/                # IEEE research paper (PDF, DOCX, LaTeX, figures)
│   └── results/              # Raw and processed experiment evaluation data
├── docs/
│   ├── audits/               # Security and phase audit reports
│   └── screenshots/          # Real screenshots of the running app
├── .env.example              # Root environment variable template
├── LICENSE                   # MIT
└── README.md                 # Project documentation
```

---

## Getting Started

### Prerequisites

- **Python 3.10+**
- **Node.js 18+** and **npm**
- **Google Gemini API Key** (obtain free from [Google AI Studio](https://aistudio.google.com/app/apikey))

---

> **Running in the cloud:** YouTube blocks transcript downloads from most data-centre
> IP ranges. On a VPS or PaaS host, live processing needs either a `cookies.txt`
> exported from a signed-in browser (`YOUTUBE_COOKIES_PATH`) or a transcript API with
> its own proxy/quota. Locally, and for the demo account (which ships with cached
> study packs), everything works without either. Any lecture already in
> `backend/output/` is served from cache with no network call.

### Backend Setup

1. Navigate to the `backend` directory:
   ```bash
   cd backend
   ```

2. Create and activate a Python virtual environment:
   ```bash
   # Windows (PowerShell)
   python -m venv venv
   .\venv\Scripts\Activate.ps1

   # Linux / macOS
   python3 -m venv venv
   source venv/bin/activate
   ```

3. Install backend dependencies and Playwright Chromium:
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```

4. Configure environment variables:
   ```bash
   cp .env.example .env
   ```
   Open `backend/.env` and add your Gemini API key:
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   ```

5. Start the backend development server:
   ```bash
   uvicorn main:app --host 127.0.0.1 --port 8000 --reload
   ```
   The backend will be available at `http://127.0.0.1:8000`. API documentation is accessible at `http://127.0.0.1:8000/docs`.

---

### Frontend Setup

1. In a new terminal, navigate to the `frontend` directory:
   ```bash
   cd frontend
   ```

2. Install dependencies:
   ```bash
   npm install
   ```

3. Start the Vite development server:
   ```bash
   npm run dev
   ```
   The dashboard will be available at `http://127.0.0.1:5173`.

---

## Optional: On-Screen Frames (slides and diagrams)

Off by default. When `FRAME_NOTES_ENABLED=true`, each lecture also captures the frames that
appeared on screen and embeds the real picture in the notes and the PDF, with its timestamp:

1. a low-resolution copy of the video is downloaded with yt-dlp;
2. ffmpeg extracts scene-change frames, plus an opening frame and a sparse interval fallback;
3. a vision model transcribes each frame verbatim and reports whether it holds a diagram,
   table or figure (transcription only — it is not allowed to interpret the subject);
4. frames with a drawing are stored under `backend/output/frames/<video_id>/` and embedded
   under the topic they appeared with.

Frames are cached per video, so regenerating a lecture reuses them with no download and no
API calls. Requires ffmpeg: `pip install imageio-ffmpeg`, or a system ffmpeg, or
`FRAME_NOTES_FFMPEG=/path/to/ffmpeg`. Every other knob is documented in `backend/.env.example`.

Check the stage on one real lecture before enabling it:

```bash
cd backend
python scripts/frames_smoke.py --url "https://www.youtube.com/watch?v=XXXXXXXXXXX"
```

It prints the download/extraction/vision timings and token usage, and writes
`frames_demo/preview.html` showing each frame with the text the model read from it.

---

## Generate notes from the command line

No server and no frontend needed:

```bash
cd backend
python scripts/make_notes.py "https://youtu.be/XXXXXXXXXXX"
```

It runs the same stages as the worker (transcript → extractive notes → optional frames →
study pack → PDF), using the key in `backend/.env`, and writes `notes_out/<video_id>.md`,
`notes_out/<video_id>.json` and `notes_out/<video_id>.pdf`. The summary prints the
timestamp audit and the path of every diagram frame that was embedded. Useful flags:
`--frames` (force the on-screen stage on for this run), `--no-frames`, `--no-pdf`, `--out DIR`, `--json`.

---

## Running Automated Tests

Run the full backend test suite (319 tests covering API contracts, authentication and
account lifecycle, timestamp bounding, URL parsing, task state machines, rate limiting
and concurrency guards):

```bash
cd backend
python -m pytest tests/ -v
```

One test skips on a fresh clone: the demo lecture PDF is a generated artifact and
`backend/output/*.pdf` is gitignored. Generate one with `scripts/make_notes.py` or by
opening a lecture in the app, and it runs too.

To build the frontend bundle:

```bash
cd frontend
npm run build
```

---

## Accounts and Security

- **Accounts:** register, sign in (JWT bearer tokens, PBKDF2-HMAC-SHA256 password hashing),
  change password, delete account (removes the account, its lectures, learning activity and
  generated files it alone used).
- **Password reset:** `/auth/forgot-password` always answers the same way, so it cannot be
  used to discover registered emails. Reset tokens are stored as SHA-256 hashes, expire
  after 30 minutes and work once.
- **Email verification:** sent on registration but never blocking - the account works
  immediately and the app shows a reminder banner until the address is confirmed.
- **Abuse protection:** per-IP limits on the credential endpoints, a per-user daily limit
  on starting lectures, and at most one lecture in flight per account.
- **Resource limits:** at most two lectures are processed at once across the whole server,
  so a small host is not taken down by a queue of jobs.
- **CORS:** the API only allows the origins listed in `CORS_ORIGINS` (local Vite origins by
  default); it never falls back to `*`.
- **Health:** `GET /health` reports `{"status": "ok", "database": "ok"}` after pinging SQLite,
  and returns 503 when the database is unavailable.

Account emails are sent through SMTP (Brevo's relay works well). With no SMTP configured
the reset and verification links are logged instead, so local development needs no secrets.

---

## Research & Evaluation Note

LectraAI was evaluated on a benchmark corpus of 7 Computer Science university lectures spanning 6.5 to 61.7 minutes (mean: 19.4 min). Key empirical findings:

- **Latency & Reliability (RQ4):** Mean end-to-end processing latency was **39.21 seconds** with a 0% failure rate ($N=7$). Latency strongly correlated with transcript length (Pearson $r = 0.98, p < 0.001$).
- **Timestamp Coverage (RQ1):** The keyword-overlap heuristic achieved **56.0% topic coverage** across the dataset; human accuracy validation remains an ongoing evaluation phase.
- **Artifact Quality (RQ2 & RQ3):** Deterministic distractor extraction produced 44.4% unique options compared to 100% for unconstrained LLM generation, confirming a measurable trade-off between strict grounding and lexical variety.

The complete 6-page research paper and reproduction scripts are located in `research/paper/`.

---

## Academic Context

Developed as a Major Project (Course: **BCS 753**, Session: **2026-27**) by students of the **Department of Computer Science & Engineering / Information Technology**, ABES Engineering College, Ghaziabad, under the guidance of **Ms. Shivani Garg** (Assistant Professor, Department of CE/IT).
