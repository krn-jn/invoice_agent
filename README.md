# Exact public base URL you will submit to the grader (no trailing slash).
PUBLIC_BASE_URL=https://your-service.onrender.com/a2a
PORT=8080

# Where to persist tasks / idempotency index / decision cache.
DATA_DIR=./data

# Optional: restrict accepted Bearer tokens (comma-separated). If unset,
# any non-empty token is accepted and used as the principal id.
# ALLOWED_TOKENS=token-user-a,token-user-b

# AI provider (OpenAI-compatible /chat/completions). Leave unset to use
# the offline heuristic fallback (no network, zero cost, demo-quality only).
# AI_BASE_URL=https://api.groq.com/openai/v1
# AI_API_KEY=sk-...
# AI_MODEL=llama-3.1-8b-instant

# Or point at a self-hosted model server, no key needed:
# AI_BASE_URL=http://your-model-host:11434/v1
# AI_MODEL=llama3.1
