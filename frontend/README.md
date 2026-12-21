# LectraAI — Frontend

React 19 + Vite single-page app for the LectraAI lecture intelligence platform.

- **Routes** live in `src/routes.jsx`: public auth routes (`/login`, `/register`,
  `/forgot-password`, `/reset-password`, `/verify-email`) and the protected
  workspace (`/dashboard`, `/process`, `/library`, `/study-tools`, `/settings`).
- **API access** goes through `src/api/client.js`, which attaches the Bearer token
  and centralises 401 handling. Point it at another backend with
  `VITE_API_BASE_URL`; it defaults to `http://127.0.0.1:8000`.
- **Layout** is composed in `src/layouts/AppShell.jsx` (desktop `TopNav`, mobile
  drawer) with shared primitives in `src/components/ui/`.
- **Features** are grouped under `src/features/`: auth, dashboard, library,
  lecture workspace, quiz, flashcards, revision, interview, settings.
- **Styling** is plain CSS with design tokens in `src/index.css` (light and dark
  themes via `src/theme/`); Tailwind utilities are available through
  `tailwind-merge`.
- **Run it:** `npm install`, then `npm run dev` for the dev server on port 5173.
- **Build it:** `npm run build` writes `dist/`, which the backend serves at `/app`.
- **Lint it:** `npm run lint` (Oxlint) — the repo expects zero errors.
- **Math and diagrams** render through KaTeX and Mermaid inside the notes and
  quiz views (`MermaidRenderer.jsx`).
- **Auth state** comes from `src/features/auth/AuthContext.jsx`, which restores
  the session from `localStorage` on load and exposes `login`, `register`,
  `logout`, `refreshUser`.
