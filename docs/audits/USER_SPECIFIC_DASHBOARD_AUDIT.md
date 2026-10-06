# LectraAI Phase 1: User-Specific Dashboard Audit Report

* **Audit Title:** Comprehensive Audit of Authentication, Database, Lecture Processing, and Dashboard Data Flow
* **Date / Time:** September 20, 2026 — 23:45 IST
* **Repository:** `itslakshay03/Lecture_Intelligence_Platform`
* **Branch:** `main`
* **Status:** READ-ONLY AUDIT COMPLETE (No code modified)

---

## 1. Executive Summary

This audit investigates the end-to-end data pipeline of LectraAI to understand why the logged-in dashboard currently displays metrics such as **"Lectures processed: 200"**, **"Study tools generated: 1000"**, **"Last activity: Sep 14"**, and placeholder/test lecture cards.

### Key Audit Findings:
1. **The Numbers are Not Pure Hardcoded Strings, but Client-Side Derived Multipliers on Legacy Test Tasks**:
   - In [`frontend/src/features/dashboard/lib/recentLectures.js`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/lib/recentLectures.js), the function `deriveStats()` computes metrics purely by counting the length of the array returned by `GET /lectures`:
     - `lectures` = `recentLectures.length` (which equals **200** because `GET /lectures` in `backend/main.py` has `limit=200`).
     - `studyTools` = `recentLectures.length * 5` (which equals **1000** because 200 * 5 = 1000).
     - `lastActivity` = formatted date of `recentLectures[0].createdAtISO` (which is **"Sep 14"** from previous automated testing runs).
2. **The Demo Account Holds 388 Legacy Test Tasks in SQLite**:
   - On backend startup (`services/auth_service.py` -> `ensure_demo_user()`), legacy unowned tasks (`user_id IS NULL`) in `tasks.db` were automatically associated with `demo@lectra.ai` (`00000000-0000-4000-8000-000000000001`). Many of these tasks are test fixtures with generic titles like `"Lecture Study Guide (vid123)"`.
   - Brand new registered users (`user_b@lectra.ai`) correctly start with **0 lectures**, **0 study tools**, and clean empty states.
3. **No Dedicated Dashboard Statistics API Exists**:
   - The backend currently has no `/dashboard/stats` or `/user/stats` endpoint.
   - Real user activity metrics (e.g., quizzes attempted, flashcards mastered, study time, subject categories) are not currently tracked or aggregated in the database.
4. **Static Visual Elements on Dashboard**:
   - [`MasteryCard.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/MasteryCard.jsx) contains static motivational copy and a hardcoded SVG polyline graph.
   - [`FeatureShortcutRow.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/FeatureShortcutRow.jsx) contains static feature descriptions.

---

## 2. Authentication Architecture

### Frontend Implementation
- **Login Component**: [`frontend/src/features/auth/LoginPage.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/auth/LoginPage.jsx) (routed at `#/login` via [`frontend/src/pages/LoginPage.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/pages/LoginPage.jsx)).
- **Session State & Store**:
  - Centralized in [`frontend/src/features/auth/AuthContext.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/auth/AuthContext.jsx) via React Context (`AuthContext`).
  - Auth token is persisted in `localStorage['lectra_auth_token']`.
  - Cached user profile is stored in `localStorage['lectra_auth_user']`.
- **API Interceptor**:
  - [`frontend/src/api/client.js`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/api/client.js) automatically injects `Authorization: Bearer <token>` into all outgoing API calls via `authHeaders()`.
  - A global 401 interceptor (`registerUnauthorizedHandler`) clears the local token and redirects cleanly to `#/login` on expired or invalid sessions.

### Backend Implementation
- **Login Endpoint**: `POST /auth/login` in [`backend/main.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/main.py#L280-L315).
  - Request: `{"email": "...", "password": "..."}`
  - Validates credentials against salted PBKDF2 hash via `verify_password()` in [`backend/services/auth_service.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/auth_service.py).
  - Returns `{"token": "<jwt_string>", "token_type": "bearer", "user": {...}}`.
- **User Identification**:
  - FastAPI Dependency: `get_current_user` in [`backend/services/auth_service.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/auth_service.py#L145-L185).
  - Validates `HS256` signature using `PyJWT` and `JWT_SECRET_KEY`.
  - Extracts subject claim (`sub`) and queries SQLite `users` table (`get_user_by_id(user_id)`).
- **User Database Table (`users`)**:
  - Defined in [`backend/services/task_repository.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/task_repository.py#L65-L79):
    ```sql
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,       -- UUIDv4 string
        email TEXT UNIQUE NOT NULL, -- Lowercase normalized email
        name TEXT NOT NULL,         -- Display name
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
    ```

---

## 3. Database Architecture

### Database Engine
- **Engine**: SQLite 3 in Write-Ahead Logging (`WAL`) mode.
- **Location**: `backend/data/tasks.db` (configured via `DB_PATH` in [`backend/config.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/config.py)).

### Tables & Schemas

1. **`users` Table**:
   - Primary user account storage.

2. **`tasks` Table** (Stores all lecture processing tasks & metadata):
   - Schema in [`backend/services/task_repository.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/task_repository.py#L80-L95):
     ```sql
     CREATE TABLE IF NOT EXISTS tasks (
         task_id TEXT PRIMARY KEY,   -- UUIDv4 string
         video_id TEXT,              -- 11-char YouTube ID
         status TEXT,                -- 'processing' | 'completed' | 'failed'
         message TEXT,               -- User-facing status progress message
         pdf_path TEXT,              -- Filesystem path to generated PDF
         created_at TEXT,            -- ISO8601 UTC timestamp
         updated_at TEXT,            -- ISO8601 UTC timestamp
         error TEXT,                 -- Error details if failed
         title TEXT,                 -- Lecture title extracted from study pack
         user_id TEXT                -- Foreign reference to users.id
     );
     CREATE INDEX IF NOT EXISTS idx_tasks_user_id ON tasks(user_id);
     CREATE INDEX IF NOT EXISTS idx_tasks_user_created_at ON tasks(user_id, created_at DESC);
     ```

3. **`task_stage_events` Table**:
   - Stores pipeline latency telemetry for research benchmarking (`task_id`, `stage`, `event`, `ts`).

### Study Tool Storage Architecture
- **Structured Study Pack**: Stored on filesystem as JSON at `backend/output/{video_id}.json`.
  - Contains: `notes`, `topics`, `quiz` (MCQs), `flashcards` (Q&A), `revision_plan`, `interview_questions`.
- **Compiled PDF**: Stored on filesystem at `backend/output/{video_id}.pdf`.
- **Database Link**: The `tasks` table stores `video_id`, `pdf_path`, `title`, and `user_id`. When a user requests content via `GET /tasks/{task_id}/content`, the backend checks `tasks.user_id == current_user.id` and reads `backend/output/{video_id}.json`.

---

## 4. Lecture Processing Flow

The complete lifecycle from user input to frontend display is:

```
1. User enters YouTube URL in LectureInput.jsx
                       ↓
2. POST /youtube (with Authorization: Bearer <token>)
                       ↓
3. FastAPI creates task row in SQLite with user_id = current_user.id
                       ↓
4. Background Worker (process_youtube_video)
   ├─ Step 1: get_transcript(url) -> YouTube Transcript API
   ├─ Step 2: generate_notes() -> Gemini 2.5 Flash API
   ├─ Step 3: parse_notes_to_study_pack() -> Writes backend/output/{video_id}.json
   ├─ Step 4: generate_pdf() -> Playwright headless PDF render -> backend/output/{video_id}.pdf
   └─ Step 5: update_task() -> sets status='completed', title, pdf_path in SQLite
                       ↓
5. Frontend polls GET /tasks/{task_id} every 2 seconds
                       ↓
6. On completion, frontend calls GET /tasks/{task_id}/content
                       ↓
7. LectureContext updates state & triggers GET /lectures
                       ↓
8. Dashboard & Library render the newly persisted lecture
```

---

## 5. Dashboard Architecture & Mock / Fake Data Locations

### Component Hierarchy
- [`frontend/src/features/dashboard/DashboardHome.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/DashboardHome.jsx) is the root component rendered inside [`frontend/src/features/lecture/LectureFlow.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/lecture/LectureFlow.jsx#L161-L167).

### Specific Metrics Audit

| Dashboard Metric | Location in Code | How It Is Currently Computed | Is It Real or Mock/Derived? |
|---|---|---|---|
| **"Lectures processed: 200"** | [`ProgressPanel.jsx:28`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/ProgressPanel.jsx#L28) | `deriveStats(recentLectures).lectures` where `recentLectures` is the array from `GET /lectures`. | **Derived**: Shows 200 because `GET /lectures` query is capped at `LIMIT 200`, and Demo User owns 388 legacy/test tasks. |
| **"Study tools generated: 1000"** | [`ProgressPanel.jsx:38`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/ProgressPanel.jsx#L38) | `deriveStats(recentLectures).studyTools = lectures * 5` in `recentLectures.js:65`. | **Derived / Fabricated multiplier**: Assumes exactly 5 tools per completed lecture regardless of actual user engagement. |
| **"Last activity: Sep 14"** | [`ProgressPanel.jsx:50`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/ProgressPanel.jsx#L50) | `formatWhen(recentLectures[0])` in `recentLectures.js:66`. | **Derived**: Formats the date of the newest task in the user's database history. |
| **"Recent Lectures" Cards** | [`RecentLectures.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/RecentLectures.jsx) | `recentLectures.slice(0, 4)`. | **Real Database Records**: Displays actual rows from `tasks.db`. For Demo User, these contain previous automated test tasks with test video IDs (`secretB`, `dQw4w9WgXcQ`, etc.). |
| **"Continue Learning" Card** | [`ContinueLearningCard.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/ContinueLearningCard.jsx) | `recentLectures[0]`. | **Real Database Record**: Shows the most recent task for the logged-in user. |
| **"Consistency Builds Mastery" Card** | [`MasteryCard.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/MasteryCard.jsx) | Hardcoded SVG polyline (`points="0,50 ... 200,26"`) and static text. | **Static / Placeholder**: No real mastery or streak calculation. |
| **"Feature Shortcut Row"** | [`FeatureShortcutRow.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/FeatureShortcutRow.jsx) | Hardcoded array of 6 features (Notes, Topics, Quiz, Flashcards, Revision, Interview). | **Static**: Launches the most recent lecture directly at that specific tab. |

---

## 6. API Infrastructure

### Does a Dashboard Statistics API Exist?
* **NO**. There is currently **no dedicated dashboard stats API endpoint** (such as `GET /dashboard/stats` or `GET /users/me/stats`).

### Existing Related APIs:
1. **`GET /lectures`** ([`backend/main.py:360`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/main.py#L360)):
   - **Method**: `GET`
   - **Auth**: `Authorization: Bearer <token>` (`get_current_user`)
   - **Query**: `SELECT * FROM tasks WHERE user_id = ? ORDER BY created_at DESC LIMIT 200`
   - **Response**: `{"lectures": [...], "count": N}`
2. **`GET /tasks/{task_id}`**:
   - Status polling endpoint.
3. **`GET /tasks/{task_id}/content`**:
   - Retrieves structured JSON study pack.
4. **`GET /download/{task_id}`**:
   - Downloads PDF notes.
5. **`GET /auth/me`**:
   - Returns basic user profile (`id`, `name`, `email`, `created_at`).

---

## 7. User Data Isolation Analysis

* **Strict Tenant Isolation on APIs**:
  - `GET /lectures` queries SQLite strictly by `user_id = current_user["id"]`.
  - `GET /tasks/{task_id}`, `GET /tasks/{task_id}/content`, and `GET /download/{task_id}` verify ownership via `get_task_for_user(task_id, current_user["id"])`. Foreign users receive HTTP 404.
  - `POST /youtube` stamps `user_id = current_user["id"]` directly from JWT claims.
* **Why Demo User Shows 200 Lectures**:
  - The demo user is seeded with ID `00000000-0000-4000-8000-000000000001`.
  - During Phase 1/Phase 2 migrations, all existing unowned test tasks were assigned to `demo@lectra.ai`.
  - A real user who registers with their own email (e.g. `student@university.edu`) starts with **0 lectures** and sees only lectures they create.

---

## 8. Exact Files That Will Need Modification Later

| File Path | Component / Function | Current Behavior | Required Future Change |
|---|---|---|---|
| [`backend/main.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/main.py) | API Routes | Lacks dedicated dashboard statistics endpoint | Add `GET /dashboard/stats` or `GET /users/me/stats` returning aggregated user-specific metrics |
| [`backend/services/task_repository.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/task_repository.py) | Repository queries | Only queries raw task rows with `LIMIT 200` | Add aggregated query functions (`get_user_dashboard_stats(user_id)`) computing total lectures, completed study packs, total study tools, quizzes taken, and actual activity history |
| [`frontend/src/api/client.js`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/api/client.js) | API Client | Only has `fetchUserLecturesApi` | Add `fetchDashboardStatsApi()` |
| [`frontend/src/features/dashboard/lib/recentLectures.js`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/lib/recentLectures.js) | `deriveStats()` | Uses client-side math (`lectures * 5`) | Deprecate naive multiplier in favor of real backend statistics |
| [`frontend/src/features/dashboard/components/ProgressPanel.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/ProgressPanel.jsx) | `ProgressPanel` | Consumes `deriveStats(recentLectures)` | Connect to real user statistics (with loading skeleton and real study engagement figures) |
| [`frontend/src/features/dashboard/components/MasteryCard.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/components/MasteryCard.jsx) | `MasteryCard` | Hardcoded static SVG and copy | Make dynamic (e.g. display user's weekly streak, completed topics count, or mastery percentage) |
| [`frontend/src/features/dashboard/DashboardHome.jsx`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/frontend/src/features/dashboard/DashboardHome.jsx) | `DashboardHome` | Passes raw `recentLectures` down | Fetch and distribute real user analytics alongside lecture history |
| [`backend/services/auth_service.py`](file:///c:/Users/LAKSHAY%20ANAND/OneDrive/Desktop/lecture-intelligence-platform/backend/services/auth_service.py) | `ensure_demo_user()` | Automatically assigns all historical unowned tasks to demo user | Provide clean sample lectures for demo user instead of assigning hundreds of noisy test runs |

---

## 9. Proposed Implementation Plan

### **PHASE 2 — Backend User Dashboard & Learning Statistics API**
1. Design and implement `GET /dashboard/stats`:
   - Compute real user metrics:
     - `total_lectures`: count of completed lectures for `current_user.id`.
     - `total_study_tools`: count of generated tools (5 per completed lecture).
     - `total_quizzes`: count of available/completed quizzes.
     - `total_flashcards`: count of generated flashcards across user study packs.
     - `last_activity`: exact timestamp of user's most recent interaction.
     - `recent_topics`: list of top subjects/topics extracted from user's study packs.
2. Add repository aggregation helpers in `task_repository.py`.
3. Add automated pytest tests for stats isolation (User A vs User B stats).

### **PHASE 3 — User Activity & Study Tool Interaction Tracking**
1. Add tracking for user learning actions (e.g., recording quiz scores, flashcards marked as mastered).
2. Store user learning progress in a lightweight `user_study_progress` table.
3. Compute real learning mastery / retention score.

### **PHASE 4 — Frontend Dynamic Dashboard Integration**
1. Connect `ProgressPanel.jsx` and `DashboardHome.jsx` to `fetchDashboardStatsApi()`.
2. Replace static `MasteryCard.jsx` with real mastery indicators (e.g., active study days, quiz accuracy, or topics mastered).
3. Add animated loading skeletons for dashboard stats.
4. Support clean zero-state for new users with onboarding tooltips.

### **PHASE 5 — Demo Account Clean Data Seeding & User Reset Utilities**
1. Clean up noisy test tasks from the demo account database.
2. Seed the demo account with 3-5 curated, high-quality sample lectures (e.g., "Machine Learning Basics", "Quantum Computing", "Python Data Structures") with realistic study packs and thumbnails.
3. Ensure automated test runs use temporary test databases or clean up after execution so they do not pollute the demo user library.
