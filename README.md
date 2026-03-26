# RoadieTutor

Sovereign AI quiz engine by BlackRoad OS. Generates adaptive quizzes using local Ollama, tracks scores in SQLite, adjusts difficulty based on performance.

No cloud. No accounts. No tokens. No dependencies beyond Python stdlib + a running Ollama.

## Quick Start

```bash
# Make sure Ollama is running
ollama serve &
ollama pull llama3.2:3b

# Run interactive quiz
python3 tutor.py

# Or run as API server (for tutor.blackroad.io)
python3 tutor.py --api

# Check your stats
python3 tutor.py --stats
```

## Features

- 18 subjects (math, physics, CS, history, writing, etc.)
- 3 difficulty levels (easy, medium, hard) with adaptive adjustment
- Ollama-powered question generation (any model)
- SQLite persistence (scores, streaks, session history)
- Interactive CLI mode
- HTTP API mode (for web frontends)
- Teaches concepts, not just grades answers (explanations on every question)

## API Endpoints

```
GET  /health     — Ollama status + DB path
GET  /subjects   — Available subjects and difficulties
GET  /stats      — All-time statistics
POST /quiz       — Generate a question {"subject": "math", "difficulty": "medium"}
POST /answer     — Submit answer {"session_id": "...", "answer": "A", ...}
```

## Environment Variables

```
OLLAMA_URL=http://localhost:11434    # Ollama server
OLLAMA_MODEL=llama3.2:3b            # Model to use
TUTOR_DB=~/.blackroad/tutor.db      # SQLite database path
TUTOR_PORT=8099                     # API server port
```

## Deploy on Pi Fleet

```bash
# On any Pi with Ollama running
scp tutor.py blackroad@alice:~/
ssh blackroad@alice "python3 tutor.py --api &"

# Now accessible at alice:8099
curl http://alice:8099/health
```

## License

Copyright 2024-2026 BlackRoad OS, Inc. All Rights Reserved.
