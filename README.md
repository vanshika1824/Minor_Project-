# Smart Competency Diagnostic & Candidate Profile Score Calculator

A full-stack career readiness and competency diagnostic platform built with **React (Vite + Tailwind CSS)**, **Flask**, **MySQL 8.x**, and **scikit-learn (TF-IDF)**. Candidates can analyze resumes, match with relevant jobs and courses, take competency quizzes, inspect skill gaps, follow learning pathways, earn verifiable certifications, build resumes, explore market insights, and collaborate in a persistent community forum.

---

## Features

- **Authentication & Profile Management** — JWT-based signup, login, and profile updates with Bcrypt password hashing (`users` table).
- **Resume Analyzer & Job Matching** — Extracts text and keywords from uploaded PDF resumes (`PyPDF2`), recommends courses, and ranks matching jobs using a lightweight TF-IDF + cosine similarity index. Saves analysis history for signed-in users (`resume_analyses`).
- **Competency Diagnostic Quiz** — Multi-category assessment with weighted scoring, competency levels, and actionable recommendations (`quiz_attempts`).
- **Skill Gap Analysis** — Compares a candidate's skills against target job titles from `job_title_des.csv` to identify missing competencies.
- **Learning Pathways** — Structured learning tracks with persistent enrollment and step-by-step completion tracking (`learning_progress`).
- **Resume Wizard** — Template-based resume generator with export options and saved resume history (`saved_resumes`).
- **Market Insights** — Trending roles, salary bands, in-demand skills, and industry growth trends.
- **Certifications & Verification** — Built-in assessments (and optional CSV-driven question banks), instant grading, and verifiable certificates (`user_certifications`).
- **Community Forum** — Persistent posts, categories, replies, likes, view counts, and live SQL statistics (`forum_posts`, `forum_replies`).
- **Health Monitoring** — `GET /health` endpoint reporting MySQL connectivity and ML index readiness.

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Frontend** | React 19, Vite 7, Tailwind CSS 4, React Router 7, Axios, Recharts, Lucide React |
| **Backend** | Python 3.12/3.13, Flask 3, Flask-CORS, Flask-JWT-Extended, Flask-Bcrypt, Gunicorn |
| **ML / NLP** | pandas, numpy, scikit-learn (TF-IDF + cosine similarity), PyPDF2 |
| **Database** | MySQL 8.x (`mysql-connector-python` with `MySQLConnectionPool`) |

---

## Project Structure

```text
.
├── backend/
│   ├── app.py                      # Flask API routes and server bootstrap
│   ├── db.py                       # MySQL connection pool, .env loader, and schema initializer
│   ├── schema.sql                  # Full MySQL 8.x schema (8 tables)
│   ├── model_pipeline.py           # PDF parsing, keyword extraction, TF-IDF job/course matching
│   ├── competency_quiz.py          # Competency quiz engine and scoring
│   ├── skill_gap_analyzer.py       # Skill gap analysis against job descriptions
│   ├── learning_pathways.py        # Structured learning paths
│   ├── resume_wizard.py            # Template-based resume generation & export
│   ├── market_insights.py          # Job market trends and salary insights
│   ├── community_forum.py          # MySQL-backed forum posts, replies, likes, and stats
│   ├── certification_system.py     # MySQL-backed certifications and verification
│   ├── requirements_optimized.txt  # Recommended lightweight dependencies (no PyTorch)
│   ├── requirements.txt            # Full dependency list
│   ├── Procfile                    # Gunicorn start command for deployment
│   ├── .env.example                # Backend environment variable template
│   └── data/                       # Runtime datasets included in repo
│       ├── job_title_des.csv       # Required (job matching, skill gap, market insights)
│       └── Courses.csv             # Course recommendations
├── frontend/
│   ├── src/
│   │   ├── config.js               # API base URL (reads VITE_API_BASE_URL)
│   │   ├── context/AuthContext.jsx # Auth state and JWT persistence
│   │   ├── components/             # Layout, Sidebar, ProtectedRoute, UploadAndSummary, Charts
│   │   └── pages/                  # Dashboard, Quiz, SkillGap, Learning, ResumeWizard, Forum, Certs, Settings, Auth
│   ├── vercel.json                 # SPA rewrite rules for Vercel
│   ├── .env.example                # Frontend environment variable template
│   └── package.json
└── .gitignore
```

---

## Database Schema (`db10`)

The schema is defined in [`backend/schema.sql`](backend/schema.sql) and applied automatically on backend startup via `db.init_db()`:

| Table | Purpose |
| --- | --- |
| `users` | User accounts, Bcrypt password hashes, timestamps |
| `resume_analyses` | Uploaded PDF keywords, matched jobs, and recommended courses |
| `quiz_attempts` | Competency quiz scores, category breakdown, responses, recommendations |
| `learning_progress` | Per-user pathway enrollment and completed step IDs |
| `forum_posts` | Community posts, categories, tags, views, likes, pin/lock flags |
| `forum_replies` | Replies linked to forum posts and authors |
| `user_certifications` | Earned certificates with UUID verification IDs and expiry dates |
| `saved_resumes` | Generated resumes from the Resume Wizard |

---

## Local Setup

### Prerequisites
- **Python 3.12+**
- **Node.js 20+** and `npm`
- **MySQL Server 8.x** running locally (default `127.0.0.1:3306`)

### 1. Clone the repository
```bash
git clone https://github.com/vanshika1824/Minor_Project-.git
cd Minor_Project-
```

### 2. Add Datasets
Place the datasets inside `backend/data/`:
- **Required**: `job_title_des.csv` (job titles and descriptions for matching, skill gap analysis, and market insights)
- **Optional**: `Courses.csv` (course recommendations), `Learning_Pathway_Index.csv`, `Placement_Interview_Quiz_Questions.csv` (if omitted, built-in learning paths and certification questions are used automatically)

### 3. Configure & Start MySQL
Make sure MySQL is running, then either let the backend auto-create the schema on startup or run it manually:
```bash
mysql -u root -p < backend/schema.sql
```

### 4. Backend Setup
```bash
cd backend
python -m venv venv

# Windows (PowerShell)
.\venv\Scripts\Activate.ps1
# macOS / Linux
source venv/bin/activate

pip install -r requirements_optimized.txt
cp .env.example .env
```

Edit `backend/.env` with your local MySQL credentials and a secret key:
```env
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=root
DB_PASSWORD=your_mysql_password
DB_NAME=db10
DB_POOL_SIZE=5
DB_SSL=false

JWT_SECRET_KEY=replace-with-a-strong-random-secret
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

Start the Flask server:
```bash
python app.py
```
The API will be available at `http://127.0.0.1:5000`. Verify with `http://127.0.0.1:5000/health`.

### 5. Frontend Setup
Open a new terminal:
```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```
The app will be available at `http://localhost:5173`.

---

## API Reference

| Area | Method & Endpoint | Auth | Description |
| --- | --- | --- | --- |
| **Health** | `GET /health` | Public | Database connectivity and TF-IDF model readiness |
| | `GET /model_status` | Public | Background TF-IDF index loading progress |
| **Auth & Profile** | `POST /register` | Public | Create a new user account |
| | `POST /login` | Public | Authenticate and receive a JWT token |
| | `GET /profile` | JWT | Fetch current user profile |
| | `PUT /profile` | JWT | Update name, email, or password |
| **Resume & Jobs** | `POST /analyze_resume` | Optional JWT | Analyze PDF resume (saved to DB if signed in) |
| | `GET /resume/history` | JWT | List past resume analyses |
| | `POST /search_jobs` | Public | Semantic/TF-IDF job search |
| **Quiz** | `GET /quiz/questions` | JWT | Fetch competency quiz questions |
| | `POST /quiz/submit` | JWT | Submit quiz answers and save score |
| | `GET /quiz/history` | JWT | List past quiz attempts |
| **Skill Gap** | `GET /skill-analysis/jobs` | JWT | List available target job titles |
| | `POST /skill-analysis/analyze` | JWT | Compare user skills against a target role |
| | `POST /skill-gap/analyze` | JWT | Detailed skill gap report |
| **Learning Paths** | `GET /learning-pathways` | JWT | List pathways and user progress |
| | `POST /learning-pathways/<id>/enroll` | JWT | Enroll in a pathway |
| | `POST /learning-pathways/<id>/complete/<step_id>` | JWT | Mark a pathway step completed |
| | `POST /learning-path/generate` | JWT | Generate a personalized learning plan |
| **Resume Wizard** | `GET /resume/templates` | JWT | List available resume templates |
| | `POST /resume/generate` | JWT | Generate and save a resume |
| | `GET /resume/saved` | JWT | List saved generated resumes |
| | `POST /resume/export/<format>` | JWT | Export a resume payload |
| **Market Insights** | `GET /market-insights` | Public | Trending jobs, salaries, demand skills, industry growth |
| | `POST /market/personalized` | JWT | Personalized market insights |
| **Forum** | `GET /forum/categories` | Optional JWT | List forum categories |
| | `GET /forum/posts` | JWT | List posts (supports `category`, `limit`, `offset`, `sort_by`) |
| | `POST /forum/posts` | JWT | Create a new post |
| | `GET /forum/posts/<id>` | JWT | Get post details and replies |
| | `POST /forum/posts/<id>/replies` (alias: `/reply`) | JWT | Add a reply to a post |
| | `POST /forum/posts/<id>/like` | JWT | Like a post |
| | `GET /forum/stats` | Public | Aggregate forum statistics |
| **Certifications** | `GET /certifications` | JWT | List available certifications |
| | `GET /certifications/user` | JWT | List earned certificates |
| | `GET /certifications/<id>/quiz` | JWT | Fetch certification quiz questions |
| | `POST /certifications/<id>/quiz/submit` | JWT | Submit answers and issue certificate if passed |
| | `GET /certifications/<id>/download` | JWT | Get verification/download link |
| | `GET /certifications/verify/<certificate_id>` | Public | Verify an issued certificate |

---

## Deployment Guide

### 1. Database (Cloud MySQL)
Provision a managed MySQL 8 instance (e.g., **Aiven**, **Railway**, or **TiDB Cloud**). The backend automatically creates all required tables on first startup via `init_db()`, or you can import `backend/schema.sql` directly.

### 2. Backend (Render / Railway)
- **Root Directory**: `backend`
- **Build Command**: `pip install -r requirements_optimized.txt`
- **Start Command**: `gunicorn -w 1 --threads 4 -b 0.0.0.0:$PORT -t 60 --access-logfile - app:app`
- **Dataset**: `backend/data/job_title_des.csv` and `backend/data/Courses.csv` are already included in the repository.
- **Environment Variables**:
  - `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`
  - `DB_SSL=true` (if required by your MySQL provider)
  - `JWT_SECRET_KEY=<strong-random-secret>`
  - `CORS_ORIGINS=https://<your-vercel-app>.vercel.app`

### 3. Frontend (Vercel)
- **Root Directory**: `frontend`
- **Build Command**: `npm run build`
- **Output Directory**: `dist`
- **Environment Variables**:
  - `VITE_API_BASE_URL=https://<your-backend-url>` (no trailing slash)

---

## Contributors

- Built as a Minor Project repository — maintained at [vanshika1824/Minor_Project-](https://github.com/vanshika1824/Minor_Project-).
