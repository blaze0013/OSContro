# OSContro

AI-powered open-source contribution finder that turns any public GitHub repository URL and optional UI bug screenshot into an architecture breakdown and 3 evidence-grounded starter tasks.

![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-8-646CFF?logo=vite&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python-009688?logo=fastapi&logoColor=white)
![Firebase](https://img.shields.io/badge/Firebase-Auth-FFCA28?logo=firebase&logoColor=black)
![Gemini](https://img.shields.io/badge/Google-Gemini-4285F4?logo=googlegemini&logoColor=white)

## Live Demo

- **Frontend (live app):** `https://os-contro.vercel.app/`
- **Backend API:** `https://oscontro.onrender.com` (health check at `/api/health`)

> **Note:** The backend runs on a free tier and may take 30–60 seconds to wake up on the first request.

## What It Does & Who It Is For

OSContro (Open Source Contributor) is built for developers and newcomers looking to make their first open-source contribution. Instead of reading through an unfamiliar codebase alone, you paste a public GitHub repository URL—and optionally attach a screenshot of a UI bug—and OSContro inspects the repository to explain how it is structured and recommend concrete, beginner-friendly places to contribute.

## Key Features

- **Google and GitHub Sign-In via Firebase:** Secure popup OAuth sign-in (`GoogleAuthProvider` and `GithubAuthProvider`) with server-side Firebase ID token verification.
- **GitHub Repository Analysis:** Fetches repository metadata, recursive file tree, `README`, `CONTRIBUTING.md`, dependency manifests, entry files, and recent open issues via the GitHub API (with an optional two-round `AGENTIC_MODE` file picker).
- **Beginner-Friendly Contribution Suggestions:** Generates exactly 3 starter tasks tagged `Beginner`, `Easy`, or `Intermediate`, each citing verified file paths or open issues from the repository plus a step-by-step PR checklist.
- **Optional UI Screenshot Diagnosis:** Accepts PNG, JPEG, or WEBP screenshots up to 5 MB and separates literal visual observations from hedged inferred causes and likely affected files.
- **Gemini Primary with Automatic Groq Fallback:** Queries Google Gemini (`google-genai`) via Google AI Studio as the primary model and automatically falls back to Groq on `429` rate limits, `5xx` server errors, timeouts, or empty/unparseable output. If a screenshot is attached and the Groq model does not support images, the fallback re-runs without the image and adds a notice in the response warnings.
- **Portable Agent Skill:** Includes [contributor-compass](.agents/skills/contributor-compass/SKILL.md) at `.agents/skills/contributor-compass/SKILL.md` for use in compatible AI coding agents.

## Workflow Flowcharts

### User Flow

```mermaid
flowchart LR
    A["Open OSContro App"] --> B["Sign In with Google or GitHub"]
    B --> C["Paste GitHub Repo URL"]
    C --> D["Optionally Upload UI Screenshot"]
    D --> E["Click Analyze Repository"]
    E --> F["View Architecture, Tasks, and PR Checklist"]
    F --> G["Click Analyze Another Repo"]
    G --> C
```

### System Architecture & Request Flow

```mermaid
flowchart TD
    A["Browser React App on Vercel"] -->|"1. OAuth Popup Sign-In"| B["Firebase Auth"]
    B -->|"2. Return Firebase ID Token"| A
    A -->|"3. POST /api/analyze with Bearer Token"| C["FastAPI Backend on Render"]
    C -->|"4. Verify ID Token"| D["Firebase Token Verification"]
    C -->|"5. Fetch Repo Tree, Files, and Issues"| E["GitHub REST API"]
    C -->|"6. Primary Analysis Request"| F["Google Gemini API"]
    F -->|"429, 5xx, Timeout, or Bad Output"| G["Groq API Fallback"]
    F -->|"Valid Output"| H["Validate JSON Schema and Evidence"]
    G -->|"Valid Output"| H
    H -->|"7. Return AnalyzeResponse JSON"| A
```

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | React 19, Vite 8, TypeScript 6, Tailwind CSS 4, Radix UI, Lucide React |
| **Backend** | Python 3.12, FastAPI, Uvicorn, Pydantic, httpx, Pillow |
| **Authentication** | Firebase Authentication (Google & GitHub OAuth), `google-auth` token verification |
| **AI Models** | Google Gemini (`google-genai` via Google AI Studio), Groq (`groq` fallback) |
| **Hosting** | Vercel (Frontend), Render (Backend) |

## Project Structure

```text
OSContro/
├── .agents/skills/contributor-compass/   # Portable Contributor Compass agent skill
├── backend/
│   ├── app/
│   │   ├── main.py                       # FastAPI app, CORS, health, and /api/me routes
│   │   ├── errors.py                     # APIError exception and JSON error contract
│   │   ├── schemas.py                    # Pydantic models for AnalyzeResponse
│   │   ├── prompts/analyze.txt           # System prompt template for repo & screenshot analysis
│   │   ├── routes/analyze.py             # POST /api/analyze multipart endpoint
│   │   └── services/
│   │       ├── auth.py                   # Firebase Bearer ID token verification
│   │       ├── fixtures.py               # Deterministic responses when FIXTURE_MODE=true
│   │       ├── gemma.py                  # Gemini primary + Groq fallback AI service
│   │       └── github.py                 # GitHub API context builder
│   ├── tests/                            # Pytest suite for auth, analyze, and fallback
│   ├── .env.example                      # Backend environment variable template
│   └── requirements.txt                  # Python dependencies
├── docs/
│   └── API_CONTRACT.md                   # Backend/frontend API contract specification
├── frontend/
│   ├── src/
│   │   ├── App.tsx                       # Auth loading gate and screen router
│   │   ├── components/                   # LoginScreen, MainScreen, RepoInput, ScreenshotUpload, results/
│   │   ├── data/mocks.ts                 # Sample mock responses
│   │   ├── lib/                          # api.ts, auth.tsx, firebase.ts, theme.tsx, validation.ts
│   │   └── types/api.ts                  # TypeScript API interfaces
│   ├── .env.example                      # Frontend environment variable template
│   └── package.json                      # Node scripts and dependencies
├── LICENSE                               # MIT License
└── README.md                             # Project documentation
```

## Getting Started Locally

### Prerequisites

- Node.js 20+ and `npm`
- Python 3.12+
- A Google AI Studio API key (`GEMINI_API_KEY`)
- A Firebase project with Google and/or GitHub sign-in providers enabled
- *(Optional)* A Groq API key (`GROQ_API_KEY`) for fallback and a GitHub personal access token (`GITHUB_TOKEN`)

### Backend Setup

```bash
cd backend
python -m venv venv
# Windows:
.\venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Fill in GEMINI_API_KEY, GEMINI_MODEL, FIREBASE_PROJECT_ID (and optional GROQ_* / GITHUB_TOKEN)

python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend Setup

```bash
cd frontend
npm install
cp .env.example .env
# Fill in VITE_API_BASE_URL and all VITE_FIREBASE_* variables

npm run dev
```

### Running Backend Tests

```bash
cd backend
python -m pytest tests/
```

## Environment Variables

### Backend (`backend/.env`)

| Variable | Purpose | Required |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | Google AI Studio API key for primary Gemini calls | Required (unless `FIXTURE_MODE=true` or `GENAI_AUTH=adc`) |
| `GEMINI_MODEL` | Exact Gemini model ID used by the primary provider | Required (unless `FIXTURE_MODE=true`) |
| `FIREBASE_PROJECT_ID` | Firebase project ID used as the audience when verifying ID tokens | Required |
| `GROQ_API_KEY` | Groq API key for automatic fallback (skipped if unset) | Optional |
| `GROQ_MODEL` | Groq model ID used when fallback triggers | Optional |
| `GITHUB_TOKEN` | GitHub token to raise API rate limits above 60 req/hr | Optional |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins (defaults to `*`) | Optional |
| `FIXTURE_MODE` | Set `true` to return canned responses without calling GitHub or AI | Optional |
| `MAX_UPLOAD_MB` | Maximum allowed screenshot size in MB (defaults to `5`) | Optional |
| `GENAI_AUTH` | `api_key` (Google AI Studio) or `adc` (Application Default Credentials) | Optional |
| `AGENTIC_MODE` | Set `true` to enable two-round file selection before analysis | Optional |
| `HOST` | Local server bind host (defaults to `0.0.0.0`) | Optional |
| `PORT` | Local server port (defaults to `8000`) | Optional |
| `AUTH_REQUIRED` | Legacy flag present in `.env.example`; backend always enforces auth | Optional |

### Frontend (`frontend/.env`)

| Variable | Purpose | Required |
| :--- | :--- | :--- |
| `VITE_API_BASE_URL` | Base URL of the FastAPI backend (e.g. `http://localhost:8000` locally) | Required |
| `VITE_FIREBASE_API_KEY` | Firebase web app API key | Required |
| `VITE_FIREBASE_AUTH_DOMAIN` | Firebase auth domain hostname without protocol or trailing slash | Required |
| `VITE_FIREBASE_PROJECT_ID` | Firebase project ID matching backend `FIREBASE_PROJECT_ID` | Required |
| `VITE_FIREBASE_APP_ID` | Firebase web app ID | Required |
| `VITE_USE_MOCK` | Controls mock health responses and mock-data UI badges (`false` in prod) | Optional |

## API Reference

| Method & Path | Auth Required | Purpose |
| :--- | :--- | :--- |
| `GET /api/health` | No | Returns server status, configured `model`, `fixture_mode`, and `auth_required` |
| `GET /api/health/model` | No | Checks that `GEMINI_MODEL` and `GEMINI_API_KEY` (or ADC / `FIXTURE_MODE`) are configured without calling the live model |
| `GET /api/me` | Yes (`Bearer <token>`) | Returns the authenticated Firebase user profile (`uid`, `name`, `email`, `picture`, `provider`) |
| `POST /api/analyze` | Yes (`Bearer <token>`) | Accepts `multipart/form-data` (`repository_url`, optional `screenshot`) and returns the structured analysis JSON |

## Deployment

### Frontend on Vercel

1. Import the repository into Vercel and set **Root Directory** to `frontend`.
2. Set **Build Command** to `npm run build` and **Output Directory** to `dist`.
3. Add `VITE_API_BASE_URL` (pointing to your Render backend URL), `VITE_USE_MOCK=false`, and all four `VITE_FIREBASE_*` environment variables.

### Backend on Render

1. Create a Web Service on Render and set **Root Directory** to `backend`.
2. Set **Build Command** to `pip install -r requirements.txt` and **Start Command** to:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
   ```
3. Configure `GEMINI_API_KEY`, `GEMINI_MODEL`, `FIREBASE_PROJECT_ID`, `CORS_ORIGINS` (your exact Vercel origin with no trailing slash), `FIXTURE_MODE=false`, and optionally `GROQ_API_KEY`, `GROQ_MODEL`, and `GITHUB_TOKEN`.

### Post-Deployment Console Setup

- **Firebase Console:** Go to **Authentication → Settings → Authorized domains** and add your Vercel domain (e.g., `your-app.vercel.app`) so Google and GitHub OAuth popups succeed.
- **GitHub OAuth App:** Set the **Authorization callback URL** to `https://<your-firebase-auth-domain>/__/auth/handler`.
- **Render CORS:** Ensure `CORS_ORIGINS` matches your Vercel URL exactly (for example `https://your-app.vercel.app`, without a trailing `/`).

## Authentication Note

Guest access has been removed from both the frontend and backend. A valid **Google** or **GitHub** sign-in via Firebase Authentication is required to access the app and call `/api/analyze` or `/api/me`; unauthenticated requests are rejected with HTTP `401 UNAUTHENTICATED`.

## Contributing

1. Fork the repository and create a feature branch from `main`.
2. Make focused changes and verify frontend types/lint (`npm run lint`, `npx tsc -p tsconfig.app.json --noEmit`) and backend tests (`python -m pytest tests/`).
3. Open a pull request describing what changed and how it was tested.

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
