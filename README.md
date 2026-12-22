# RepoChat

Chat with a GitHub repository and get answers grounded in its source files.

RepoChat indexes a public GitHub repository, stores a private per-user copy of the index in Supabase, and answers questions by routing each request between a lightweight direct model call and a deeper RLM (Recursive Language Model) pass over the indexed code.

## What it does

- Indexes a GitHub repository (shallow clone, parse, upload index to Supabase Storage)
- Keeps repositories private per user; each user can keep up to 2 repositories
- Answers questions with cited file paths from the indexed code
- Saves chat history per repository
- Supports two answer modes:
  - **Free**: uses server-configured OpenRouter key(s) with a daily token quota
  - **BYOK**: uses your own OpenAI, Anthropic, or OpenRouter key (encrypted at rest on the server)
- Uses Google sign-in through Supabase Auth

## Project structure

```text
.
├── backend/    # FastAPI API: indexing, query routing, RLM, Supabase/storage, key vault
└── frontend/   # Next.js app: sign-in, repo upload, chat, key management
```

## How it works

1. `/upload-repo` sends a GitHub URL to `POST /api/loadrepo`.
2. The backend checks whether that user already indexed the same repo/commit.
3. If not cached, it shallow-clones the repo, parses it into JSON indexes, enforces the size cap, and uploads the index under `{user_id}/{owner}/{repo}/{sha}/` in Supabase Storage.
4. `/chat` sends questions to `POST /api/userquery`.
5. The backend downloads the user's index to a temp directory, builds a fresh RLM context, routes the question, returns an answer plus cited file paths, then cleans up.

## Prerequisites

- Python 3.12+
- Node.js 20+ and `pnpm`
- A Supabase project (Auth, Postgres, Storage)
- An OpenRouter API key for free-tier mode, or a provider key for BYOK
- A GitHub token (optional; raises GitHub API rate limits)

## Setup

### 1. Clone the repository

```bash
git clone git@github.com:aadityasingh9601/Codebase_Analyzer.git
cd Codebase_Analyzer
```

### 2. Set up Supabase

In your Supabase project:

1. Create a Storage bucket (default name: `repo-contexts`).
2. Enable the Google provider under **Authentication > Providers**.
3. Add the frontend auth callback URL as an allowed redirect URL: `http://localhost:3000/auth/callback` (and your production URL when deployed).
4. Run these SQL files in the SQL editor (in this order where dependencies exist):
   - `backend/supabase_repos_table.sql`
   - `backend/supabase_messages_table.sql`
   - `backend/supabase_user_api_keys.sql`
   - `backend/supabase_user_usage.sql`

### 3. Configure the backend

```bash
cp backend/.env.example backend/.env
```

Fill in `backend/.env`:

```env
AI_API_KEY_1=                 # free-tier OpenRouter key (add AI_API_KEY_2/_3 for rotation)
MASTER_SECRET=                # required for BYOK encryption at rest
GITHUB_TOKEN=                 # optional

CORS_ALLOW_ORIGINS=http://localhost:3000,http://127.0.0.1:3000

SUPABASE_URL=
SUPABASE_PUBLISHABLE_KEY=
SUPABASE_SECRET_KEY=
SUPABASE_JWKS_URL=
SUPABASE_BUCKET=repo-contexts
```

Generate a master secret:

```bash
python backend/generate_master_secret.py
```

Copy the generated value into `MASTER_SECRET`. Keep it private. Rotating it makes existing stored BYOK keys undecryptable.

### 4. Run the backend

```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py --port 8000 --reload
```

Health check:

```bash
curl http://127.0.0.1:8000/api/health
```

### 5. Configure the frontend

```bash
cp frontend/.env.example frontend/.env.local
```

Fill in `frontend/.env.local`:

```env
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=
BACKEND_URL=http://127.0.0.1:8000
```

### 6. Run the frontend

```bash
cd frontend
pnpm install
pnpm dev
```

Open `http://localhost:3000`.

## Usage

1. Sign in with Google.
2. On `/upload-repo`, paste a GitHub repository URL and index it.
3. Ask questions on `/chat`. Answers include the file paths they used.
4. Optionally add your own provider key on `/keys` to use BYOK mode.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/loadrepo` | Index a GitHub repo for the signed-in user |
| `GET` | `/api/repos` | List the user's indexed repos |
| `POST` | `/api/userquery` | Ask a question about a selected repo |
| `GET` | `/api/messages` | Load saved chat messages for a repo |
| `POST` | `/api/messages` | Save a chat message |
| `GET` | `/api/keys` | List saved BYOK key metadata |
| `PUT` | `/api/keys` | Add a BYOK provider key |
| `PATCH` | `/api/keys/{id}` | Update a key's priority |
| `DELETE` | `/api/keys/{id}` | Remove a key |
| `GET` | `/api/usage` | Read free-tier token usage |
| `GET` | `/api/health` | Liveness/config check |

## Limits and notes

- Max 2 repositories per user.
- Parsed index size cap: 50 MB.
- Indexing is synchronous from the client perspective and can take several minutes on large repositories.
- Repositories and messages are scoped to the authenticated user.
- BYOK plaintext keys are not stored; the backend stores only an encrypted blob and a last-4 hint.
- Free-tier usage is metered by daily token count.

## Development

Frontend:

```bash
cd frontend
pnpm lint
pnpm exec tsc --noEmit
pnpm build
```

Backend:

```bash
cd backend
pytest
```

## License

No license file is currently included in this repository.
