from flask import Flask, request, jsonify
from flask_cors import CORS
import mysql.connector
from flask_bcrypt import Bcrypt
from flask_jwt_extended import (
    JWTManager, create_access_token, jwt_required, get_jwt_identity
)
from datetime import datetime, timedelta
import json
import pandas as pd
import threading
import secrets
import os
from pathlib import Path

from db import init_db, get_cursor, check_db_health

from model_pipeline import (
    extract_text_from_pdf,
    extract_keywords_from_text,
    find_similar_jobs,
    recommend_courses,
    build_job_index
)

# Import new modules
from competency_quiz import CompetencyQuiz
from skill_gap_analyzer import SkillGapAnalyzer
from learning_pathways import LearningPathways
from resume_wizard import ResumeWizard
from market_insights import MarketInsights
from community_forum import CommunityForum
from certification_system import CertificationSystem

# ---------------- APP SETUP ---------------- #
app = Flask(__name__)

_default_origins = [
    "http://localhost:5173",
    "http://localhost:5174",
    "http://localhost:5175",
    "http://localhost:5176",
    "http://localhost:5177",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
    "http://127.0.0.1:5175",
    "http://127.0.0.1:5176",
    "http://127.0.0.1:5177",
]
_env_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]
_allowed_origins = list(dict.fromkeys(_default_origins + _env_origins))

CORS(
    app,
    supports_credentials=True,
    resources={r"/*": {"origins": _allowed_origins}},
    allow_headers=["Content-Type", "Authorization"],
    expose_headers=["Authorization"]
)
bcrypt = Bcrypt(app)

app.config["JWT_SECRET_KEY"] = os.getenv("JWT_SECRET_KEY") or secrets.token_urlsafe(32)
app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=int(os.getenv("JWT_EXPIRES_HOURS", "24")))
app.config["JWT_TOKEN_LOCATION"] = ["headers"]
app.config["JWT_HEADER_NAME"] = "Authorization"
app.config["JWT_HEADER_TYPE"] = "Bearer"
jwt = JWTManager(app)

# JWT error handlers return JSON so frontend can handle auth failures cleanly
@jwt.unauthorized_loader
def unauthorized_response(callback):
    return jsonify({"error": "Missing Authorization Header"}), 401

@jwt.invalid_token_loader
def invalid_token_response(callback):
    return jsonify({"error": "Invalid token"}), 401

@jwt.expired_token_loader
def expired_token_response(jwt_header, jwt_payload):
    return jsonify({"error": "Token has expired"}), 401

def get_current_user_id():
    identity = get_jwt_identity()
    return int(identity)

# ---------------- DATABASE INIT ---------------- #
try:
    init_db()
    print("✓ MySQL database connected and schema verified")
except Exception as e:
    print("Warning: could not initialize MySQL at startup:", e)

# Memory-optimized: No FAISS or sentence-transformers
# Using lightweight TF-IDF for job matching instead
BASE_DIR = Path(__file__).resolve().parent
JOB_DF = None
COURSES_DF = None

JOB_VECTORIZER = None  # TF-IDF vectorizer instead of FAISS index
JOB_TFIDF_MATRIX = None  # Sparse matrix instead of dense embeddings

MODEL_READY = False
MODEL_ERROR = None

MODEL_PROGRESS = {
    "loaded": 0,
    "total": 100
}

# Initialize new modules
COMPETENCY_QUIZ = CompetencyQuiz()
SKILL_ANALYZER = None  # Will be initialized after data loading
LEARNING_PATHWAYS = None  # Will be initialized after data loading
RESUME_WIZARD = ResumeWizard()
MARKET_INSIGHTS = None  # Will be initialized after data loading
COMMUNITY_FORUM = CommunityForum()
CERTIFICATION_SYSTEM = CertificationSystem()

def format_learning_pathway(pathway_id, pathway):
    modules = pathway.get("modules", [])
    steps = []

    for index, module in enumerate(modules):
        skills = ", ".join(module.get("skills", []))
        courses = module.get("courses", [])
        resources = []

        for course in courses:
            if isinstance(course, dict):
                title = course.get("title", "Course")
                resources.append({
                    "title": title,
                    "url": course.get("url") or f"https://www.coursera.org/search?query={title.replace(' ', '%20')}"
                })
            else:
                resources.append({
                    "title": course,
                    "url": f"https://www.coursera.org/search?query={course.replace(' ', '%20')}"
                })

        steps.append({
            "id": f"{pathway_id}-step-{index + 1}",
            "title": module.get("name", f"Step {index + 1}"),
            "description": f"Build skills in {skills}." if skills else "Complete this learning module.",
            "type": "Module",
            "duration": module.get("duration_label") or f"{module.get('duration', 1)} weeks",
            "resources": resources
        })

    duration_weeks = pathway.get("duration_weeks", 0)
    difficulty = pathway.get("difficulty") or "Beginner"
    if not pathway.get("difficulty"):
        if duration_weeks >= 24:
            difficulty = "Advanced"
        elif duration_weeks >= 20:
            difficulty = "Intermediate"

    return {
        "id": pathway_id,
        "title": pathway.get("name", pathway_id.replace("_", " ").title()),
        "description": pathway.get("description") or f"A structured {duration_weeks}-week path with {len(steps)} modules.",
        "difficulty": difficulty,
        "duration": pathway.get("duration_label") or f"{duration_weeks} weeks",
        "steps": steps
    }

def get_user_learning_progress(user_id):
    """Fetch learning pathway progress for a user from MySQL."""
    with get_cursor(dictionary=True) as cur:
        cur.execute(
            """
            SELECT pathway_id, enrolled, completed_steps, completed_count
            FROM learning_progress
            WHERE user_id = %s
            """,
            (int(user_id),)
        )
        rows = cur.fetchall()

    progress = {}
    for row in rows:
        raw_steps = row.get("completed_steps")
        if isinstance(raw_steps, list):
            steps = raw_steps
        else:
            try:
                steps = json.loads(raw_steps or "[]")
            except (TypeError, json.JSONDecodeError):
                steps = []
        progress[row["pathway_id"]] = {
            "enrolled": bool(row.get("enrolled", 1)),
            "completed": int(row.get("completed_count", len(steps))),
            "completed_steps": steps,
        }
    return progress

def save_user_learning_progress(user_id, pathway_id, enrolled=True, completed_steps=None):
    """Insert or update a user's progress on a learning pathway in MySQL."""
    steps = list(dict.fromkeys(completed_steps or []))
    with get_cursor(dictionary=True, commit=True) as cur:
        cur.execute(
            """
            INSERT INTO learning_progress (user_id, pathway_id, enrolled, completed_steps, completed_count)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
              enrolled = VALUES(enrolled),
              completed_steps = VALUES(completed_steps),
              completed_count = VALUES(completed_count)
            """,
            (int(user_id), pathway_id, 1 if enrolled else 0, json.dumps(steps), len(steps))
        )
    return get_user_learning_progress(user_id)

def ensure_market_insights():
    global JOB_DF, MARKET_INSIGHTS

    if MARKET_INSIGHTS is not None:
        return MARKET_INSIGHTS

    if JOB_DF is None:
        job_path = BASE_DIR / "data" / "job_title_des.csv"
        JOB_DF = pd.read_csv(job_path)
        JOB_DF.columns = [c.strip().lower() for c in JOB_DF.columns]

    MARKET_INSIGHTS = MarketInsights(job_df=JOB_DF)
    return MARKET_INSIGHTS

def ensure_skill_analyzer():
    global JOB_DF, SKILL_ANALYZER

    if SKILL_ANALYZER is not None:
        return SKILL_ANALYZER

    if JOB_DF is None:
        job_path = BASE_DIR / "data" / "job_title_des.csv"
        JOB_DF = pd.read_csv(job_path)
        JOB_DF.columns = [c.strip().lower() for c in JOB_DF.columns]

    SKILL_ANALYZER = SkillGapAnalyzer(job_df=JOB_DF)
    return SKILL_ANALYZER

def format_market_insights(insights):
    trending_jobs = []
    for index, job in enumerate(insights.get("trending_jobs", [])):
        trending_jobs.append({
            "title": job.get("title", "Job Role"),
            "company": job.get("company", "Multiple companies"),
            "location": job.get("location", insights.get("location", "Global")),
            "salary_range": job.get("salary_range", "60k - 140k"),
            "growth": job.get("growth", 0),
            "category": job.get("category", "Technology" if index % 2 == 0 else "Business")
        })

    salary_insights = []
    raw_salary = insights.get("salary_insights", {})
    if isinstance(raw_salary, dict):
        for role, salary in raw_salary.items():
            salary_insights.append({
                "role": role,
                "entry_level": f"{salary.get('entry', 0):,}",
                "mid_level": f"{salary.get('mid', 0):,}",
                "senior_level": f"{salary.get('senior', 0):,}",
                "demand": "High" if salary.get("growth", 0) >= 8 else "Medium"
            })
    else:
        salary_insights = raw_salary

    demand_skills = []
    for skill in insights.get("skill_demand", []):
        name = skill.get("skill", "Skill")
        demand_skills.append({
            "name": name,
            "description": f"Demand score: {skill.get('demand_score', 'N/A')}",
            "growth": f"{skill.get('growth', 0)}%",
        })

    industry_trends = []
    for industry in insights.get("industry_growth", []):
        name = industry.get("name", "Industry")
        growth = industry.get("growth_rate", 0)
        industry_trends.append({
            "title": f"{name} hiring is {industry.get('trend', 'Growing').lower()}",
            "description": f"{name} shows {growth}% projected growth with strong hiring activity.",
            "impact": "High" if growth >= 10 else "Medium" if growth >= 5 else "Low",
            "timeline": insights.get("timeframe", "month").title(),
            "industry": name
        })

    top_skills = [skill["name"] for skill in demand_skills[:3]]

    return {
        "trending_jobs": trending_jobs,
        "salary_insights": salary_insights,
        "demand_skills": demand_skills,
        "industry_trends": industry_trends,
        "personalized_recommendations": [
            {
                "title": "Focus on high-growth skills",
                "description": f"Prioritize {', '.join(top_skills) if top_skills else 'technical and communication skills'} to improve your market fit."
            },
            {
                "title": "Track roles with rising demand",
                "description": "Compare your profile against the trending roles and close the most visible skill gaps first."
            }
        ],
        "job_alerts": [
            job["title"]
            for job in trending_jobs[:5]
        ]
    }

def format_certification(certification):
    return {
        "id": certification.get("id"),
        "title": certification.get("name", certification.get("title", "Certification")),
        "description": certification.get("description", ""),
        "skills": certification.get("skills_tested", certification.get("skills", [])),
        "difficulty": certification.get("difficulty", "Beginner"),
        "duration": f"{certification.get('duration_minutes', 0)} minutes",
        "prerequisites": certification.get("prerequisites", "None"),
        "passing_score": certification.get("passing_score", 70),
        "eligible": certification.get("eligible", True),
        "user_has_cert": certification.get("user_has_cert", False)
    }

def format_user_certificate(certificate):
    return {
        "id": certificate.get("certification_id", certificate.get("id")),
        "certificate_id": certificate.get("id"),
        "title": certificate.get("certification_name", "Certification"),
        "description": f"Score: {round(certificate.get('score', 0), 1)}%",
        "earned_date": certificate.get("issued_at", datetime.now().isoformat()),
        "expires_at": certificate.get("expires_at"),
        "download_url": certificate.get("verification_url", "#")
    }

def score_certification_quiz(certification_id, answers, user_id):
    certification = CERTIFICATION_SYSTEM.certifications.get(certification_id)
    if not certification:
        raise ValueError(f"Certification {certification_id} not found")

    questions = CERTIFICATION_SYSTEM.get_assessment_questions(certification_id)[:10]
    if not questions:
        questions = CERTIFICATION_SYSTEM.get_certification_quiz(certification_id)

    score_map = {
        "Beginner": 25,
        "Intermediate": 50,
        "Advanced": 75,
        "Expert": 100
    }

    total = len(questions) or 1
    earned = 0
    details = []

    for question in questions:
        answer = answers.get(question["id"])
        correct_answer = question.get("correct_answer")

        if correct_answer is not None:
            options = question.get("options", [])
            if isinstance(correct_answer, int) and 0 <= correct_answer < len(options):
                expected = options[correct_answer]
            else:
                expected = correct_answer
            passed_question = str(answer or "").strip().lower() == str(expected).strip().lower()
            points = 100 if passed_question else 0
        else:
            points = score_map.get(answer, 0)
            passed_question = points >= 50

        earned += points
        details.append({
            "question": question["question"],
            "correct": passed_question
        })

    score = round(earned / total, 1)
    passed = score >= certification.get("passing_score", 70)

    result = {
        "score": score,
        "passed": passed,
        "passing_score": certification.get("passing_score", 70),
        "details": details
    }

    if passed:
        result["certificate"] = CERTIFICATION_SYSTEM.issue_certificate(
            user_id,
            certification_id,
            score
        )

    return result

# ---------------- LOAD DATA ---------------- #
def load_data():
    global JOB_DF, COURSES_DF, SKILL_ANALYZER, LEARNING_PATHWAYS, MARKET_INSIGHTS, CERTIFICATION_SYSTEM

    print("Loading datasets...")
    job_path = BASE_DIR / "data" / "job_title_des.csv"
    course_path = BASE_DIR / "data" / "Courses.csv"
    pathway_path = BASE_DIR / "data" / "Learning_Pathway_Index.csv"
    certification_path = BASE_DIR / "data" / "Placement_Interview_Quiz_Questions.csv"

    if not job_path.exists():
        raise FileNotFoundError(f"Required dataset not found: {job_path}")

    JOB_DF = pd.read_csv(job_path)
    JOB_DF.columns = [c.strip().lower() for c in JOB_DF.columns]

    if course_path.exists():
        COURSES_DF = pd.read_csv(course_path)
        COURSES_DF.columns = [c.strip().lower() for c in COURSES_DF.columns]
    else:
        COURSES_DF = pd.DataFrame()
        print(f"Warning: optional dataset not found, using empty course dataset: {course_path}")

    if pathway_path.exists():
        PATHWAY_DF = pd.read_csv(pathway_path)
        PATHWAY_DF.columns = [c.strip().lower() for c in PATHWAY_DF.columns]
    else:
        PATHWAY_DF = pd.DataFrame()
        print(f"Warning: optional dataset not found, using built-in learning paths: {pathway_path}")

    if certification_path.exists():
        CERTIFICATION_DF = pd.read_csv(certification_path)
        CERTIFICATION_DF.columns = [c.strip().lower() for c in CERTIFICATION_DF.columns]
    else:
        CERTIFICATION_DF = pd.DataFrame()
        print(f"Warning: optional dataset not found, using built-in certification content: {certification_path}")

    # Initialize dependent modules
    SKILL_ANALYZER = SkillGapAnalyzer(job_df=JOB_DF)
    LEARNING_PATHWAYS = LearningPathways(courses_df=PATHWAY_DF if not PATHWAY_DF.empty else None)
    MARKET_INSIGHTS = MarketInsights(job_df=JOB_DF)
    CERTIFICATION_SYSTEM = CertificationSystem(questions_df=CERTIFICATION_DF if not CERTIFICATION_DF.empty else None)

    print("Datasets loaded and modules initialized")

# ---------------- PROGRESS CALLBACK ---------------- #
def progress_callback(done, total):
    MODEL_PROGRESS["loaded"] = done
    MODEL_PROGRESS["total"] = total if total != 0 else 1

# Memory-optimized background loader (no FAISS/embeddings)
def background_load_pipeline():
    global JOB_VECTORIZER, JOB_TFIDF_MATRIX, MODEL_READY, MODEL_ERROR

    try:
        print("Building lightweight TF-IDF job index...")
        job_df = JOB_DF
        if job_df is None:
            raise RuntimeError("Job dataset not loaded")

        # Returns (vectorizer, tfidf_matrix, job_df) - all lightweight
        vectorizer, tfidf_matrix, job_df_indexed = build_job_index(
            job_df,
            cache_path=str(BASE_DIR / "data" / "job_embs.npy"),
            progress_callback=progress_callback
        )

        JOB_VECTORIZER = vectorizer
        JOB_TFIDF_MATRIX = tfidf_matrix

        MODEL_READY = True
        MODEL_PROGRESS["loaded"] = MODEL_PROGRESS["total"]

        print("✓ TF-IDF index built successfully (memory-efficient)")

    except Exception as e:
        MODEL_ERROR = str(e)
        MODEL_READY = False
        print("Error while building job index:", e)

def start_background_loading():
    thread = threading.Thread(
        target=background_load_pipeline,
        daemon=True
    )
    thread.start()

# ---------------- ROUTES ---------------- #
@app.route('/')
def home():
    return "Welcome!"

@app.route('/health', methods=['GET'])
def health():
    db_ok, db_info = check_db_health()
    status_code = 200 if db_ok else 503
    return jsonify({
        "status": "ok" if db_ok else "degraded",
        "database": {"connected": db_ok, "name" if db_ok else "error": db_info},
        "model_ready": MODEL_READY,
        "model_error": MODEL_ERROR,
    }), status_code

#  Register
@app.route('/register', methods=['POST'])
def register():
    data = request.get_json() or {}

    name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''

    if not name or not email or not password:
        return jsonify({"error": "Name, email, and password are required"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    hashed_pass = bcrypt.generate_password_hash(password).decode('utf-8')

    try:
        with get_cursor(dictionary=True, commit=True) as cur:
            cur.execute(
                "INSERT INTO users (name, email, password) VALUES (%s, %s, %s)",
                (name, email, hashed_pass)
            )
            new_user_id = cur.lastrowid

        return jsonify({
            "message": "User registered successfully!",
            "user": {"id": new_user_id, "name": name, "email": email}
        }), 201

    except mysql.connector.IntegrityError:
        return jsonify({"error": "Email already exists"}), 409
    except mysql.connector.Error as err:
        print("REGISTER DATABASE ERROR:", err)
        return jsonify({"error": "Database error during registration"}), 500

# 🔑 Login
@app.route('/login', methods=['POST'])
def login():
    try:
        data = request.get_json() or {}

        email = (data.get('email') or '').strip().lower()
        password = data.get('password') or ''

        if not email or not password:
            return jsonify({
                "error": "Email and password are required"
            }), 400

        with get_cursor(dictionary=True) as login_cursor:
            login_cursor.execute(
                "SELECT id, name, email, password FROM users WHERE email=%s",
                (email,)
            )
            user = login_cursor.fetchone()

        if not user:
            return jsonify({
                "error": "User not found"
            }), 404

        if not bcrypt.check_password_hash(user["password"], password):
            return jsonify({
                "error": "Invalid password"
            }), 401

        access_token = create_access_token(
            identity=str(user["id"])
        )

        return jsonify({
            "message": "Login successful!",
            "token": access_token,
            "user": {
                "id": user["id"],
                "name": user["name"],
                "email": user["email"]
            }
        }), 200

    except mysql.connector.Error as err:
        print("LOGIN DATABASE ERROR:", err)
        return jsonify({
            "error": "Database error during login",
            "message": str(err)
        }), 500

    except Exception as e:
        print("LOGIN ERROR:", e)
        return jsonify({
            "error": "Login failed",
            "message": str(e)
        }), 500

# 👤 Profile
@app.route('/profile', methods=['GET', 'PUT'])
@jwt_required()
def profile():
    try:
        user_id = get_current_user_id()

        if request.method == 'PUT':
            data = request.get_json() or {}
            name = (data.get("name") or "").strip()
            email = (data.get("email") or "").strip().lower()
            current_password = data.get("current_password") or ""
            new_password = data.get("new_password") or ""

            if not name or not email:
                return jsonify({"error": "Name and email are required"}), 400

            with get_cursor(dictionary=True, commit=True) as cur:
                cur.execute("SELECT id, name, email, password FROM users WHERE id=%s", (user_id,))
                existing_user = cur.fetchone()

                if not existing_user:
                    return jsonify({"error": "User not found"}), 404

                if new_password:
                    if not current_password:
                        return jsonify({"error": "Current password is required"}), 400

                    if not bcrypt.check_password_hash(existing_user["password"], current_password):
                        return jsonify({"error": "Current password is incorrect"}), 400

                    if len(new_password) < 6:
                        return jsonify({"error": "New password must be at least 6 characters"}), 400

                    hashed_pass = bcrypt.generate_password_hash(new_password).decode("utf-8")
                    cur.execute(
                        "UPDATE users SET name=%s, email=%s, password=%s WHERE id=%s",
                        (name, email, hashed_pass, user_id)
                    )
                else:
                    cur.execute(
                        "UPDATE users SET name=%s, email=%s WHERE id=%s",
                        (name, email, user_id)
                    )

            return jsonify({
                "message": "Profile updated successfully",
                "user": {
                    "id": user_id,
                    "name": name,
                    "email": email
                }
            }), 200

        with get_cursor(dictionary=True) as cur:
            cur.execute(
                "SELECT id, name, email, created_at FROM users WHERE id=%s",
                (user_id,)
            )
            user = cur.fetchone()

        if not user:
            return jsonify({"error": "User not found"}), 404

        if user.get("created_at") and hasattr(user["created_at"], "isoformat"):
            user["created_at"] = user["created_at"].isoformat()

        return jsonify({"user": user}), 200

    except mysql.connector.IntegrityError:
        return jsonify({"error": "Email already exists"}), 409
    except mysql.connector.Error as err:
        print("PROFILE DATABASE ERROR:", err)
        return jsonify({"error": "Database error while updating profile"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

#  Model Status
@app.route('/model_status', methods=['GET'])
def model_status():
    try:
        if MODEL_ERROR:
            return jsonify({
                "status": "error",
                "message": MODEL_ERROR
            })

        if MODEL_READY:
            return jsonify({
                "status": "ready",
                "progress": 100
            })

        total = MODEL_PROGRESS["total"] or 1
        progress = (MODEL_PROGRESS["loaded"] / total) * 100

        return jsonify({
            "status": "loading",
            "progress": round(progress, 2)
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500

# Resume Analyzer
@app.route("/analyze_resume", methods=["POST"])
@jwt_required(optional=True)
def analyze_resume():
    try:
        if MODEL_ERROR:
            return jsonify({
                "status": "error",
                "message": MODEL_ERROR
            }), 500

        if "resume" not in request.files:
            return jsonify({"error": "No file uploaded"}), 400

        pdf = request.files["resume"]
        filename = (pdf.filename or "").strip() or None
        text = extract_text_from_pdf(pdf)

        if not text.strip():
            return jsonify({"error": "Empty resume"}), 400

        keywords = extract_keywords_from_text(text)
        if isinstance(keywords, list):
            keywords = [
                {"keyword": kw} if isinstance(kw, str) else kw
                for kw in keywords
            ]
        else:
            keywords = []

        course_recs = recommend_courses(keywords, COURSES_DF)

        if not MODEL_READY:
            return jsonify({
                "status": "loading",
                "keywords": keywords,
                "matched_jobs": [],
                "recommended_courses": course_recs,
                "message": "Model is still loading..."
            }), 200

        matched_jobs = find_similar_jobs(
            text, JOB_DF, JOB_VECTORIZER, JOB_TFIDF_MATRIX, topk=5
        )

        # Persist analysis when user is authenticated
        identity = get_jwt_identity()
        analysis_id = None
        if identity is not None:
            try:
                with get_cursor(dictionary=True, commit=True) as cur:
                    cur.execute(
                        """
                        INSERT INTO resume_analyses
                          (user_id, filename, extracted_keywords, matched_jobs, recommended_courses)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            int(identity),
                            filename,
                            json.dumps(keywords),
                            json.dumps(matched_jobs),
                            json.dumps(course_recs),
                        )
                    )
                    analysis_id = cur.lastrowid
            except Exception as db_err:
                print("Warning: could not save resume analysis:", db_err)

        return jsonify({
            "status": "success",
            "analysis_id": analysis_id,
            "keywords": keywords,
            "matched_jobs": matched_jobs,
            "recommended_courses": course_recs
        }), 200

    except Exception as e:
        print("ERROR:", e)
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500

@app.route("/resume/history", methods=["GET"])
@jwt_required()
def get_resume_history():
    """Return past resume analyses for the logged-in user."""
    try:
        user_id = get_current_user_id()
        with get_cursor(dictionary=True) as cur:
            cur.execute(
                """
                SELECT id, filename, extracted_keywords, matched_jobs, recommended_courses, created_at
                FROM resume_analyses
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (user_id,)
            )
            rows = cur.fetchall()

        history = []
        for row in rows:
            history.append({
                "id": row["id"],
                "filename": row["filename"],
                "keywords": json.loads(row["extracted_keywords"]) if isinstance(row["extracted_keywords"], str) else row["extracted_keywords"],
                "matched_jobs": json.loads(row["matched_jobs"]) if isinstance(row["matched_jobs"], str) else row["matched_jobs"],
                "recommended_courses": json.loads(row["recommended_courses"]) if isinstance(row["recommended_courses"], str) else row["recommended_courses"],
                "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
            })
        return jsonify({"status": "success", "history": history}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/search_jobs", methods=["POST"])
def search_jobs():
    try:
        if MODEL_ERROR:
            return jsonify({
                "status": "error",
                "message": MODEL_ERROR
            }), 500

        if not MODEL_READY:
            return jsonify({
                "status": "loading",
                "jobs": [],
                "message": "Model is still loading..."
            }), 200

        data = request.get_json() or {}
        query = data.get("query") or request.args.get("q")

        if not query or not query.strip():
            return jsonify({"error": "Search query is required"}), 400

        matched_jobs = find_similar_jobs(query, JOB_DF, JOB_VECTORIZER, JOB_TFIDF_MATRIX, topk=10)

        return jsonify({
            "status": "success",
            "jobs": matched_jobs
        }), 200

    except Exception as e:
        print("SEARCH ERROR:", e)
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- COMPETENCY QUIZ ENDPOINTS ---------------- #

@app.route("/quiz/questions", methods=["GET"])
@jwt_required()
def get_quiz_questions():
    """Get competency quiz questions"""
    try:
        category = request.args.get('category')
        questions = COMPETENCY_QUIZ.get_questions_by_category(category)

        return jsonify({
            "status": "success",
            "questions": questions
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/quiz/submit", methods=["POST"])
@jwt_required()
def submit_quiz():
    """Submit quiz answers, persist attempt in MySQL, and return competency scores"""
    try:
        user_id = get_current_user_id()
        data = request.get_json() or {}

        responses = data.get('responses') or []
        if not responses and isinstance(data.get('answers'), dict):
            responses = [
                {"question_id": qid, "answer": ans}
                for qid, ans in data['answers'].items()
            ]

        scores = COMPETENCY_QUIZ.calculate_competency_score(responses)

        attempt_id = None
        try:
            with get_cursor(dictionary=True, commit=True) as cur:
                cur.execute(
                    """
                    INSERT INTO quiz_attempts
                      (user_id, overall_score, category_scores, responses, recommendations)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        user_id,
                        float(scores.get("overall_score", 0)),
                        json.dumps(scores.get("category_scores", [])),
                        json.dumps(responses),
                        json.dumps(scores.get("recommendations", [])),
                    )
                )
                attempt_id = cur.lastrowid
        except Exception as db_err:
            print("Warning: could not save quiz attempt:", db_err)

        return jsonify({
            "status": "success",
            "attempt_id": attempt_id,
            "scores": scores
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/quiz/history", methods=["GET"])
@jwt_required()
def get_quiz_history():
    """Return past quiz attempts for the logged-in user."""
    try:
        user_id = get_current_user_id()
        with get_cursor(dictionary=True) as cur:
            cur.execute(
                """
                SELECT id, overall_score, category_scores, recommendations, created_at
                FROM quiz_attempts
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (user_id,)
            )
            rows = cur.fetchall()

        history = [
            {
                "id": row["id"],
                "overall_score": float(row["overall_score"]),
                "category_scores": json.loads(row["category_scores"]) if isinstance(row["category_scores"], str) else row["category_scores"],
                "recommendations": json.loads(row["recommendations"]) if isinstance(row["recommendations"], str) else (row["recommendations"] or []),
                "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
            }
            for row in rows
        ]
        return jsonify({"status": "success", "history": history}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- SKILL GAP ANALYSIS ENDPOINTS ---------------- #

@app.route("/skill-analysis/jobs", methods=["GET"])
@jwt_required()
def get_skill_analysis_jobs():
    """Get job titles from job_title_des.csv for skill gap analysis."""
    try:
        analyzer = ensure_skill_analyzer()
        limit = int(request.args.get("limit", 200))
        return jsonify({
            "status": "success",
            "jobs": analyzer.get_available_jobs(limit=limit)
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/skill-analysis/analyze", methods=["POST"])
@jwt_required()
def analyze_selected_job_skills():
    """Analyze skill gaps for a selected job title using job_title_des.csv."""
    try:
        data = request.get_json() or {}
        job_title = data.get("job_title") or data.get("target_job") or ""
        user_skills = data.get("user_skills", {})

        if not job_title:
            return jsonify({"error": "Job title is required"}), 400

        analyzer = ensure_skill_analyzer()
        return jsonify(analyzer.analyze_job_fit(job_title, user_skills)), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/skill-gap/analyze", methods=["POST"])
@jwt_required()
def analyze_skill_gaps():
    """Analyze skill gaps for a target job"""
    try:
        user_id = get_current_user_id()
        data = request.get_json()

        user_skills = data.get('user_skills', {})
        target_job = data.get('target_job') or data.get('job_title', '')

        if not target_job:
            return jsonify({"error": "Target job is required"}), 400

        analyzer = ensure_skill_analyzer()
        gaps = analyzer.analyze_skill_gaps(user_skills, target_job)

        return jsonify({
            "status": "success",
            "skill_gaps": gaps
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/learning-path/generate", methods=["POST"])
@jwt_required()
def generate_learning_path():
    """Generate personalized learning pathway"""
    try:
        user_id = get_current_user_id()
        data = request.get_json()

        user_profile = data.get('user_profile', {})
        skill_gaps = data.get('skill_gaps', [])
        target_role = data.get('target_role', '')

        pathway = LEARNING_PATHWAYS.create_personalized_pathway(
            user_profile, skill_gaps, target_role
        )

        return jsonify({
            "status": "success",
            "pathway": pathway
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/learning-pathways", methods=["GET"])
@jwt_required()
def get_learning_pathways():
    """Get all available learning pathways"""
    try:
        user_id = get_current_user_id()
        raw_pathways = LEARNING_PATHWAYS.get_all_pathways()
        pathways = [
            format_learning_pathway(pathway_id, pathway)
            for pathway_id, pathway in raw_pathways.items()
        ]

        return jsonify({
            "status": "success",
            "pathways": pathways,
            "progress": get_user_learning_progress(user_id)
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/learning-pathways/<pathway_id>/enroll", methods=["POST"])
@jwt_required()
def enroll_learning_pathway(pathway_id):
    """Enroll the current user in a learning pathway (persisted in MySQL)"""
    try:
        user_id = get_current_user_id()
        raw_pathways = LEARNING_PATHWAYS.get_all_pathways()

        if pathway_id not in raw_pathways:
            return jsonify({"error": "Learning pathway not found"}), 404

        existing = get_user_learning_progress(user_id).get(pathway_id, {})
        progress = save_user_learning_progress(
            user_id,
            pathway_id,
            enrolled=True,
            completed_steps=existing.get("completed_steps", []),
        )

        return jsonify({
            "success": True,
            "progress": progress
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/learning-pathways/<pathway_id>/complete/<step_id>", methods=["POST"])
@jwt_required()
def complete_learning_pathway_step(pathway_id, step_id):
    """Mark a learning pathway step as complete (persisted in MySQL)"""
    try:
        user_id = get_current_user_id()
        raw_pathways = LEARNING_PATHWAYS.get_all_pathways()

        if pathway_id not in raw_pathways:
            return jsonify({"error": "Learning pathway not found"}), 404

        valid_step_ids = {
            f"{pathway_id}-step-{index + 1}"
            for index, _module in enumerate(raw_pathways[pathway_id].get("modules", []))
        }
        if step_id not in valid_step_ids:
            return jsonify({"error": "Learning pathway step not found"}), 404

        existing = get_user_learning_progress(user_id).get(pathway_id, {})
        steps = list(existing.get("completed_steps", []))
        if step_id not in steps:
            steps.append(step_id)

        progress = save_user_learning_progress(
            user_id,
            pathway_id,
            enrolled=True,
            completed_steps=steps,
        )

        return jsonify({
            "success": True,
            "progress": progress
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- MARKET INSIGHTS ENDPOINTS ---------------- #

@app.route("/market-insights", methods=["GET"])
def get_market_insights():
    """Get market insights and trends"""
    try:
        location = request.args.get('location')
        timeframe = request.args.get('timeframe', 'month')

        market_insights = ensure_market_insights()
        insights = market_insights.get_job_market_trends(location, timeframe)
        formatted_insights = format_market_insights(insights)

        return jsonify({
            "status": "success",
            "insights": formatted_insights
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/market/personalized", methods=["POST"])
@jwt_required()
def get_personalized_insights():
    """Get personalized market insights"""
    try:
        user_id = get_current_user_id()
        data = request.get_json()

        user_profile = data.get('user_profile', {})

        insights = MARKET_INSIGHTS.get_personalized_insights(user_profile)

        return jsonify({
            "status": "success",
            "insights": insights
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- RESUME WIZARD ENDPOINTS ---------------- #

@app.route("/resume/templates", methods=["GET"])
@jwt_required()
def get_resume_templates():
    """Get available resume templates"""
    try:
        templates = [
            {
                "id": template_id,
                "name": template.get("name", template_id.title()),
                "description": template.get("style", "")
            }
            for template_id, template in RESUME_WIZARD.templates.items()
        ]

        return jsonify({
            "status": "success",
            "templates": templates
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/resume/generate", methods=["POST"])
@jwt_required()
def generate_resume():
    """Generate resume from user profile and save to MySQL"""
    try:
        user_id = get_current_user_id()
        data = request.get_json() or {}

        user_profile = data.get('user_profile') or data.get('data', {})
        job_title = data.get('job_title')
        template = data.get('template', 'modern')

        resume = RESUME_WIZARD.generate_resume(user_profile, job_title, template)

        resume_id = None
        try:
            with get_cursor(dictionary=True, commit=True) as cur:
                cur.execute(
                    """
                    INSERT INTO saved_resumes (user_id, job_title, template, resume_data)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (user_id, job_title, template, json.dumps(resume))
                )
                resume_id = cur.lastrowid
        except Exception as db_err:
            print("Warning: could not save generated resume:", db_err)

        return jsonify({
            "status": "success",
            "resume_id": resume_id,
            "resume": resume
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/resume/saved", methods=["GET"])
@jwt_required()
def get_saved_resumes():
    """Return resumes generated by the current user."""
    try:
        user_id = get_current_user_id()
        with get_cursor(dictionary=True) as cur:
            cur.execute(
                """
                SELECT id, job_title, template, resume_data, created_at
                FROM saved_resumes
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (user_id,)
            )
            rows = cur.fetchall()

        resumes = [
            {
                "id": row["id"],
                "job_title": row["job_title"],
                "template": row["template"],
                "resume": json.loads(row["resume_data"]) if isinstance(row["resume_data"], str) else row["resume_data"],
                "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
            }
            for row in rows
        ]
        return jsonify({"status": "success", "resumes": resumes}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/resume/export/<format>", methods=["POST"])
@jwt_required()
def export_resume(format):
    """Export resume in different formats"""
    try:
        user_id = get_current_user_id()
        data = request.get_json()

        resume_data = data.get('resume_data', {})

        exported = RESUME_WIZARD.export_resume(resume_data, format)

        return jsonify({
            "status": "success",
            "exported_resume": exported
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- COMMUNITY FORUM ENDPOINTS ---------------- #

@app.route("/forum/categories", methods=["GET"])
@jwt_required(optional=True)
def get_forum_categories():
    """Get forum categories list for frontend dropdowns/filters."""
    categories = [
        {"id": cat_id, "name": label}
        for cat_id, label in COMMUNITY_FORUM.categories.items()
    ]
    return jsonify({
        "status": "success",
        "categories": categories
    }), 200

@app.route("/forum/posts", methods=["GET"])
@jwt_required()
def get_forum_posts():
    """Get forum posts"""
    try:
        category = request.args.get('category')
        if category == 'all':
            category = None
        limit = int(request.args.get('limit', 20))
        offset = int(request.args.get('offset', 0))
        sort_by = request.args.get('sort_by', 'created_at')

        posts = COMMUNITY_FORUM.get_posts(category, limit, offset, sort_by)

        return jsonify({
            "status": "success",
            "posts": posts
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/forum/posts", methods=["POST"])
@jwt_required()
def create_forum_post():
    """Create a new forum post"""
    try:
        user_id = get_current_user_id()
        data = request.get_json() or {}

        title = data.get('title')
        content = data.get('content')
        category = data.get('category')
        tags = data.get('tags', [])

        if not all([title, content, category]):
            return jsonify({"error": "Title, content, and category are required"}), 400

        post = COMMUNITY_FORUM.create_post(user_id, title, content, category, tags)

        return jsonify({
            "status": "success",
            "success": True,
            "post": post
        }), 201

    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/forum/posts/<post_id>", methods=["GET"])
@jwt_required()
def get_forum_post(post_id):
    """Get a specific forum post"""
    try:
        post = COMMUNITY_FORUM.get_post(post_id)

        if not post:
            return jsonify({"error": "Post not found"}), 404

        return jsonify({
            "status": "success",
            "post": post
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/forum/posts/<post_id>/reply", methods=["POST"])
@app.route("/forum/posts/<post_id>/replies", methods=["POST"])
@jwt_required()
def reply_to_post(post_id):
    """Reply to a forum post"""
    try:
        user_id = get_current_user_id()
        data = request.get_json() or {}

        content = data.get('content')

        if not content:
            return jsonify({"error": "Reply content is required"}), 400

        reply = COMMUNITY_FORUM.add_reply(post_id, user_id, content)

        if not reply:
            return jsonify({"error": "Could not add reply"}), 400

        updated_post = COMMUNITY_FORUM.get_post(post_id, increment_views=False)
        return jsonify({
            "status": "success",
            "success": True,
            "reply": reply,
            "replies": updated_post["replies"] if updated_post else [reply]
        }), 201

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/forum/posts/<post_id>/like", methods=["POST"])
@jwt_required()
def like_forum_post(post_id):
    """Increment likes on a forum post."""
    try:
        user_id = get_current_user_id()
        liked = COMMUNITY_FORUM.like_post(post_id, user_id)
        if not liked:
            return jsonify({"error": "Post not found"}), 404
        post = COMMUNITY_FORUM.get_post(post_id, increment_views=False)
        return jsonify({
            "status": "success",
            "success": True,
            "likes": post["likes"] if post else 0
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/forum/stats", methods=["GET"])
def get_forum_stats():
    """Get forum statistics"""
    try:
        stats = COMMUNITY_FORUM.get_forum_stats()

        return jsonify({
            "status": "success",
            "stats": stats
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- CERTIFICATION ENDPOINTS ---------------- #

@app.route("/certifications", methods=["GET"])
@jwt_required()
def get_certifications():
    """Get available certifications"""
    try:
        user_id = get_current_user_id()

        # Get user profile for eligibility check
        with get_cursor(dictionary=True) as cur:
            cur.execute("SELECT id, name, email FROM users WHERE id=%s", (user_id,))
            user = cur.fetchone()

        if not user:
            return jsonify({"error": "User not found"}), 404

        user_profile = {
            'id': user['id'],
            'skill_scores': {}
        }

        certifications = [
            format_certification(certification)
            for certification in CERTIFICATION_SYSTEM.get_available_certifications(user_profile)
        ]

        return jsonify({
            "status": "success",
            "certifications": certifications
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/<certification_id>/start", methods=["POST"])
@jwt_required()
def start_certification_assessment(certification_id):
    """Start a certification assessment"""
    try:
        user_id = get_current_user_id()

        assessment = CERTIFICATION_SYSTEM.start_assessment(user_id, certification_id)

        return jsonify({
            "status": "success",
            "assessment": assessment
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/assessment/submit", methods=["POST"])
@jwt_required()
def submit_certification_assessment():
    """Submit certification assessment"""
    try:
        user_id = get_current_user_id()
        data = request.get_json()

        assessment_id = data.get('assessment_id')
        answers = data.get('answers', {})

        if not assessment_id:
            return jsonify({"error": "Assessment ID is required"}), 400

        result = CERTIFICATION_SYSTEM.submit_assessment(assessment_id, answers)

        return jsonify({
            "status": "success",
            "result": result
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/user", methods=["GET"])
@jwt_required()
def get_user_certifications():
    """Get user's certifications"""
    try:
        user_id = get_current_user_id()

        certifications = [
            format_user_certificate(certificate)
            for certificate in CERTIFICATION_SYSTEM.get_user_certifications(user_id)
        ]

        return jsonify({
            "status": "success",
            "certifications": certifications
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/<certification_id>/quiz", methods=["GET"])
@jwt_required()
def get_certification_quiz(certification_id):
    """Get quiz for a certification"""
    try:
        questions = CERTIFICATION_SYSTEM.get_certification_quiz(certification_id)
        return jsonify({
            "status": "success",
            "quiz": {
                "certification_id": certification_id,
                "questions": questions
            }
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/<certification_id>/quiz/submit", methods=["POST"])
@jwt_required()
def submit_certification_quiz(certification_id):
    """Submit frontend certification quiz answers"""
    try:
        user_id = get_current_user_id()
        data = request.get_json() or {}
        answers = data.get("answers", {})
        result = score_certification_quiz(certification_id, answers, user_id)

        return jsonify(result), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/<certification_id>/download", methods=["GET"])
@jwt_required()
def download_certificate(certification_id):
    """Return a mock download link for earned certificates"""
    try:
        user_id = get_current_user_id()
        user_certificates = CERTIFICATION_SYSTEM.get_user_certifications(user_id)
        certificate = next(
            (
                cert for cert in user_certificates
                if cert.get("certification_id") == certification_id
            ),
            None
        )

        if not certificate:
            return jsonify({"error": "Certificate not found"}), 404

        return jsonify({
            "download_url": certificate.get("verification_url", f"/certificates/{certificate['id']}")
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/certifications/verify/<certificate_id>", methods=["GET"])
def verify_certificate(certificate_id):
    """Verify certificate authenticity"""
    try:
        verification = CERTIFICATION_SYSTEM.verify_certificate(certificate_id)

        return jsonify({
            "status": "success",
            "verification": verification
        }), 200

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---------------- START SERVER ---------------- #
_APP_BOOTSTRAPPED = False
def bootstrap_app():
    global _APP_BOOTSTRAPPED
    if _APP_BOOTSTRAPPED:
        return
    try:
        load_data()                 # Load CSVs
        start_background_loading()  # Build TF-IDF index in background
        _APP_BOOTSTRAPPED = True
    except Exception as exc:
        print("Warning: bootstrap_app failed:", exc)

if os.getenv("WERKZEUG_RUN_MAIN") == "true" or __name__ != "__main__":
    bootstrap_app()

if __name__ == "__main__":
    bootstrap_app()
    app.run(debug=os.getenv("FLASK_DEBUG", "true").lower() == "true")
