#!/usr/bin/env python3
"""
RoadieTutor — Sovereign AI Quiz Engine
=======================================

The first BlackRoad product that actually works.

Generates adaptive quizzes using local Ollama, tracks scores in SQLite,
adjusts difficulty based on performance. No cloud, no accounts, no tokens.

Usage:
  python3 tutor.py                    # Interactive mode
  python3 tutor.py --subject math     # Start with a subject
  python3 tutor.py --api              # Run as HTTP server (port 8099)

Requirements:
  - Python 3.10+
  - Ollama running locally (any model: llama3.2, mistral, qwen2.5, etc.)
  - No other dependencies (stdlib only + urllib for Ollama)

BlackRoad OS, Inc. — Proprietary
"""

import json
import sqlite3
import time
import urllib.request
import urllib.error
import os
import sys
import hashlib
from datetime import datetime, timezone
from pathlib import Path

# ============================================================
# Configuration
# ============================================================

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
DB_PATH = Path(os.environ.get("TUTOR_DB", str(Path.home() / ".blackroad" / "tutor.db")))
PORT = int(os.environ.get("TUTOR_PORT", "8099"))

SUBJECTS = [
    "math", "algebra", "geometry", "calculus", "statistics",
    "physics", "chemistry", "biology",
    "computer-science", "python", "networking", "security",
    "history", "geography", "economics",
    "english", "writing", "vocabulary",
]

DIFFICULTIES = ["easy", "medium", "hard"]


# ============================================================
# Database
# ============================================================

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            subject TEXT NOT NULL,
            difficulty TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            questions INTEGER DEFAULT 0,
            correct INTEGER DEFAULT 0,
            streak INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            question TEXT NOT NULL,
            choices TEXT,
            correct_answer TEXT NOT NULL,
            user_answer TEXT,
            is_correct INTEGER,
            explanation TEXT,
            time_taken_ms INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS stats (
            subject TEXT NOT NULL,
            difficulty TEXT NOT NULL,
            total_questions INTEGER DEFAULT 0,
            total_correct INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0,
            last_played TEXT,
            PRIMARY KEY (subject, difficulty)
        )
    """)
    conn.commit()
    return conn


# ============================================================
# Ollama Integration
# ============================================================

def ollama_generate(prompt, system="You are a tutor.", temperature=0.7):
    """Call Ollama API. Returns generated text."""
    payload = json.dumps({
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "system": system,
        "stream": False,
        "options": {"temperature": temperature}
    }).encode()

    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
            return data.get("response", "").strip()
    except urllib.error.URLError as e:
        return None
    except Exception as e:
        return None


def ollama_available():
    """Check if Ollama is running."""
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/tags")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
            models = [m["name"] for m in data.get("models", [])]
            return True, models
    except Exception:
        return False, []


# ============================================================
# Question Generation
# ============================================================

QUESTION_PROMPT = """Generate exactly 1 multiple-choice question about {subject} at {difficulty} difficulty level.

Rules:
- Return ONLY valid JSON, nothing else
- Format: {{"question": "...", "choices": ["A) ...", "B) ...", "C) ...", "D) ..."], "correct": "A", "explanation": "..."}}
- The correct answer letter must match one of the choices
- The explanation should teach the concept, not just say "correct"
- {difficulty_guide}

Return ONLY the JSON object:"""

DIFFICULTY_GUIDES = {
    "easy": "Basic recall and simple concepts. A beginner should get this right.",
    "medium": "Requires understanding and application. Some thought needed.",
    "hard": "Requires deep understanding, multi-step reasoning, or edge cases.",
}


def generate_question(subject, difficulty):
    """Generate a quiz question using Ollama."""
    prompt = QUESTION_PROMPT.format(
        subject=subject,
        difficulty=difficulty,
        difficulty_guide=DIFFICULTY_GUIDES[difficulty],
    )

    system = (
        "You are RoadieTutor, a sovereign AI tutor by BlackRoad OS. "
        "You teach concepts deeply, not just test them. "
        "Always return valid JSON. No markdown, no extra text."
    )

    response = ollama_generate(prompt, system=system, temperature=0.8)
    if not response:
        return None

    # Parse JSON from response (handle common LLM quirks)
    try:
        # Try direct parse
        q = json.loads(response)
    except json.JSONDecodeError:
        # Try to extract JSON from response
        start = response.find("{")
        end = response.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                q = json.loads(response[start:end])
            except json.JSONDecodeError:
                return None
        else:
            return None

    # Validate structure
    required = {"question", "choices", "correct", "explanation"}
    if not required.issubset(q.keys()):
        return None
    if not isinstance(q["choices"], list) or len(q["choices"]) < 2:
        return None
    if q["correct"] not in "ABCD"[:len(q["choices"])]:
        return None

    return q


def generate_question_with_retry(subject, difficulty, retries=3):
    """Try multiple times to generate a valid question."""
    for attempt in range(retries):
        q = generate_question(subject, difficulty)
        if q:
            return q
    # Fallback: generate without strict JSON requirement
    return None


# ============================================================
# Adaptive Difficulty
# ============================================================

def get_adaptive_difficulty(conn, subject):
    """Determine difficulty based on past performance."""
    row = conn.execute(
        "SELECT total_questions, total_correct FROM stats WHERE subject = ? ORDER BY difficulty",
        (subject,)
    ).fetchall()

    if not row:
        return "easy"

    total_q = sum(r[0] for r in row)
    total_c = sum(r[1] for r in row)

    if total_q < 5:
        return "easy"

    accuracy = total_c / total_q if total_q > 0 else 0

    if accuracy >= 0.8:
        return "hard"
    elif accuracy >= 0.5:
        return "medium"
    else:
        return "easy"


# ============================================================
# Session Management
# ============================================================

def create_session(conn, subject, difficulty):
    """Start a new quiz session."""
    session_id = hashlib.sha256(
        f"{subject}-{difficulty}-{time.time()}".encode()
    ).hexdigest()[:16]

    conn.execute(
        "INSERT INTO sessions (id, subject, difficulty, started_at) VALUES (?, ?, ?, ?)",
        (session_id, subject, difficulty, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    return session_id


def record_answer(conn, session_id, question, choices, correct_answer,
                  user_answer, is_correct, explanation, time_taken_ms):
    """Record an answer and update stats."""
    conn.execute(
        """INSERT INTO answers (session_id, question, choices, correct_answer,
           user_answer, is_correct, explanation, time_taken_ms, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (session_id, question, json.dumps(choices), correct_answer,
         user_answer, int(is_correct), explanation, time_taken_ms,
         datetime.now(timezone.utc).isoformat()),
    )

    # Update session
    conn.execute(
        "UPDATE sessions SET questions = questions + 1, correct = correct + ? WHERE id = ?",
        (int(is_correct), session_id),
    )

    # Update streak
    if is_correct:
        conn.execute(
            "UPDATE sessions SET streak = streak + 1 WHERE id = ?",
            (session_id,),
        )
        conn.execute(
            "UPDATE sessions SET best_streak = MAX(best_streak, streak) WHERE id = ?",
            (session_id,),
        )
    else:
        conn.execute(
            "UPDATE sessions SET streak = 0 WHERE id = ?",
            (session_id,),
        )

    conn.commit()


def update_stats(conn, subject, difficulty, is_correct, streak):
    """Update cumulative stats."""
    conn.execute(
        """INSERT INTO stats (subject, difficulty, total_questions, total_correct, best_streak, last_played)
           VALUES (?, ?, 1, ?, ?, ?)
           ON CONFLICT (subject, difficulty) DO UPDATE SET
             total_questions = total_questions + 1,
             total_correct = total_correct + ?,
             best_streak = MAX(best_streak, ?),
             last_played = ?""",
        (subject, difficulty, int(is_correct), streak,
         datetime.now(timezone.utc).isoformat(),
         int(is_correct), streak, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()


def get_session_stats(conn, session_id):
    """Get current session stats."""
    row = conn.execute(
        "SELECT questions, correct, streak, best_streak FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if row:
        q, c, s, bs = row
        return {
            "questions": q, "correct": c,
            "accuracy": round(c / q * 100, 1) if q > 0 else 0,
            "streak": s, "best_streak": bs,
        }
    return None


def get_all_stats(conn):
    """Get all-time stats."""
    rows = conn.execute(
        "SELECT subject, difficulty, total_questions, total_correct, best_streak, last_played "
        "FROM stats ORDER BY last_played DESC"
    ).fetchall()
    return [
        {"subject": r[0], "difficulty": r[1], "questions": r[2],
         "correct": r[3], "accuracy": round(r[3] / r[2] * 100, 1) if r[2] > 0 else 0,
         "best_streak": r[4], "last_played": r[5]}
        for r in rows
    ]


# ============================================================
# Interactive CLI
# ============================================================

def print_banner():
    print()
    print("  RoadieTutor by BlackRoad OS")
    print("  Sovereign AI Quiz Engine")
    print("  " + "-" * 30)
    print()


def pick_subject():
    print("Subjects:")
    for i, s in enumerate(SUBJECTS, 1):
        print(f"  {i:2d}. {s}")
    print()
    while True:
        choice = input("Pick a subject (number or name): ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(SUBJECTS):
            return SUBJECTS[int(choice) - 1]
        if choice.lower() in SUBJECTS:
            return choice.lower()
        # Fuzzy match
        matches = [s for s in SUBJECTS if choice.lower() in s]
        if len(matches) == 1:
            return matches[0]
        print(f"  Not found. Try again.")


def run_interactive():
    """Main interactive quiz loop."""
    print_banner()

    # Check Ollama
    available, models = ollama_available()
    if not available:
        print(f"  Ollama not running at {OLLAMA_URL}")
        print(f"  Start it with: ollama serve")
        print(f"  Then pull a model: ollama pull {OLLAMA_MODEL}")
        sys.exit(1)

    if OLLAMA_MODEL.split(":")[0] not in [m.split(":")[0] for m in models]:
        print(f"  Model {OLLAMA_MODEL} not found. Available: {', '.join(models[:5])}")
        if models:
            print(f"  Try: OLLAMA_MODEL={models[0]} python3 tutor.py")
        sys.exit(1)

    print(f"  Ollama: {OLLAMA_URL} ({OLLAMA_MODEL})")
    print()

    conn = init_db()
    subject = pick_subject()
    difficulty = get_adaptive_difficulty(conn, subject)
    print(f"\n  Subject: {subject}")
    print(f"  Difficulty: {difficulty} (adaptive)")
    print(f"  Type 'quit' to stop, 'stats' for scores, 'harder'/'easier' to adjust\n")

    session_id = create_session(conn, subject, difficulty)
    question_num = 0

    while True:
        question_num += 1
        print(f"--- Question {question_num} [{difficulty}] ---\n")

        # Generate question
        print("  Generating...", end="", flush=True)
        q = generate_question_with_retry(subject, difficulty)
        print("\r" + " " * 20 + "\r", end="")

        if not q:
            print("  Failed to generate question. Retrying with different phrasing...")
            q = generate_question_with_retry(subject, difficulty)
            if not q:
                print("  Still failed. Try a different subject or check Ollama.")
                continue

        # Display question
        print(f"  {q['question']}\n")
        for choice in q["choices"]:
            print(f"    {choice}")
        print()

        # Get answer
        start_time = time.time()
        while True:
            answer = input("  Your answer (A/B/C/D): ").strip().upper()
            if answer in ("QUIT", "Q"):
                break
            if answer == "STATS":
                stats = get_session_stats(conn, session_id)
                if stats:
                    print(f"\n  Session: {stats['questions']} questions, "
                          f"{stats['correct']} correct ({stats['accuracy']}%), "
                          f"streak: {stats['streak']}, best: {stats['best_streak']}\n")
                continue
            if answer == "HARDER":
                idx = DIFFICULTIES.index(difficulty)
                if idx < len(DIFFICULTIES) - 1:
                    difficulty = DIFFICULTIES[idx + 1]
                    print(f"  Difficulty: {difficulty}\n")
                continue
            if answer == "EASIER":
                idx = DIFFICULTIES.index(difficulty)
                if idx > 0:
                    difficulty = DIFFICULTIES[idx - 1]
                    print(f"  Difficulty: {difficulty}\n")
                continue
            if answer in "ABCD"[:len(q["choices"])]:
                break
            print("  Enter A, B, C, or D")

        if answer in ("QUIT", "Q"):
            break

        elapsed = int((time.time() - start_time) * 1000)
        is_correct = answer == q["correct"]

        # Record
        record_answer(conn, session_id, q["question"], q["choices"],
                      q["correct"], answer, is_correct, q["explanation"], elapsed)

        session_stats = get_session_stats(conn, session_id)
        update_stats(conn, subject, difficulty, is_correct, session_stats["streak"])

        # Feedback
        if is_correct:
            streak = session_stats["streak"]
            streak_msg = f" (streak: {streak})" if streak > 1 else ""
            print(f"\n  Correct!{streak_msg}")
        else:
            print(f"\n  Wrong. The answer was {q['correct']}.")

        # Always show explanation (teach, don't just grade)
        print(f"\n  {q['explanation']}\n")

        # Adaptive difficulty adjustment
        if session_stats["questions"] >= 3 and session_stats["questions"] % 3 == 0:
            new_diff = get_adaptive_difficulty(conn, subject)
            if new_diff != difficulty:
                difficulty = new_diff
                print(f"  [Difficulty adjusted to {difficulty}]\n")

    # End session
    conn.execute(
        "UPDATE sessions SET ended_at = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(), session_id),
    )
    conn.commit()

    # Final stats
    stats = get_session_stats(conn, session_id)
    if stats and stats["questions"] > 0:
        print(f"\n  Session Complete!")
        print(f"  Questions: {stats['questions']}")
        print(f"  Correct:   {stats['correct']}")
        print(f"  Accuracy:  {stats['accuracy']}%")
        print(f"  Best streak: {stats['best_streak']}")

    # All-time
    all_stats = get_all_stats(conn)
    if all_stats:
        total_q = sum(s["questions"] for s in all_stats)
        total_c = sum(s["correct"] for s in all_stats)
        print(f"\n  All-time: {total_q} questions, {total_c} correct "
              f"({round(total_c/total_q*100,1) if total_q > 0 else 0}%)")

    print()
    conn.close()


# ============================================================
# HTTP API Server (for tutor.blackroad.io)
# ============================================================

def run_api():
    """Simple HTTP API server."""
    from http.server import HTTPServer, BaseHTTPRequestHandler

    conn = init_db()

    class TutorHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # Quiet logging

        def send_json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_json({})

        def do_GET(self):
            if self.path == "/health":
                available, models = ollama_available()
                self.send_json({
                    "status": "ok",
                    "ollama": available,
                    "model": OLLAMA_MODEL,
                    "db": str(DB_PATH),
                })

            elif self.path == "/subjects":
                self.send_json({"subjects": SUBJECTS, "difficulties": DIFFICULTIES})

            elif self.path == "/stats":
                self.send_json({"stats": get_all_stats(conn)})

            elif self.path == "/":
                self.send_json({
                    "name": "RoadieTutor",
                    "version": "1.0.0",
                    "by": "BlackRoad OS, Inc.",
                    "endpoints": {
                        "GET /health": "Health check",
                        "GET /subjects": "Available subjects",
                        "GET /stats": "All-time statistics",
                        "POST /quiz": "Generate a quiz question",
                        "POST /answer": "Submit an answer",
                    }
                })
            else:
                self.send_json({"error": "not found"}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length > 0 else {}

            if self.path == "/quiz":
                subject = body.get("subject", "math")
                difficulty = body.get("difficulty") or get_adaptive_difficulty(conn, subject)

                q = generate_question_with_retry(subject, difficulty)
                if q:
                    session_id = create_session(conn, subject, difficulty)
                    self.send_json({
                        "session_id": session_id,
                        "subject": subject,
                        "difficulty": difficulty,
                        "question": q["question"],
                        "choices": q["choices"],
                        "_correct": q["correct"],  # Hidden from frontend ideally
                        "_explanation": q["explanation"],
                    })
                else:
                    self.send_json({"error": "failed to generate question"}, 500)

            elif self.path == "/answer":
                session_id = body.get("session_id")
                answer = body.get("answer", "").upper()
                question = body.get("question", "")
                correct = body.get("correct", "")
                explanation = body.get("explanation", "")
                choices = body.get("choices", [])

                is_correct = answer == correct
                record_answer(conn, session_id, question, choices, correct,
                              answer, is_correct, explanation, 0)

                stats = get_session_stats(conn, session_id)
                row = conn.execute(
                    "SELECT subject FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row and stats:
                    update_stats(conn, row[0],
                                 body.get("difficulty", "medium"),
                                 is_correct, stats["streak"])

                self.send_json({
                    "is_correct": is_correct,
                    "correct_answer": correct,
                    "explanation": explanation,
                    "stats": stats,
                })

            else:
                self.send_json({"error": "not found"}, 404)

    server = HTTPServer(("0.0.0.0", PORT), TutorHandler)
    print(f"  RoadieTutor API running on http://0.0.0.0:{PORT}")
    print(f"  Ollama: {OLLAMA_URL} ({OLLAMA_MODEL})")
    print(f"  Database: {DB_PATH}")
    print(f"  Endpoints: /health /subjects /stats /quiz /answer")
    server.serve_forever()


# ============================================================
# Entry Point
# ============================================================

if __name__ == "__main__":
    if "--api" in sys.argv:
        run_api()
    elif "--stats" in sys.argv:
        conn = init_db()
        stats = get_all_stats(conn)
        if stats:
            print(f"\n{'Subject':<20} {'Diff':<8} {'Q':>4} {'Correct':>8} {'Accuracy':>9} {'Streak':>7}")
            print("-" * 60)
            for s in stats:
                print(f"{s['subject']:<20} {s['difficulty']:<8} {s['questions']:>4} "
                      f"{s['correct']:>8} {s['accuracy']:>8.1f}% {s['best_streak']:>7}")
        else:
            print("  No stats yet. Run a quiz first!")
        conn.close()
    elif "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
    else:
        run_interactive()
