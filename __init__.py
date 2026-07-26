"""Auth model: every Bearer token is treated as identifying a distinct
principal (per spec: "Treat every Bearer token as a separate user"). If
ALLOWED_TOKENS is set in the environment (comma-separated), tokens are
additionally checked against that allowlist and unknown tokens are
rejected with 403. If unset, any non-empty token is accepted and the
token string itself is used as the principal id.
"""
import os
import re

_BEARER_RE = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)


def _allowed_tokens():
    raw = os.environ.get("ALLOWED_TOKENS")
    if not raw:
        return None
    return {t.strip() for t in raw.split(",") if t.strip()}


def authenticate(headers) -> dict:
    """headers: an http.client.HTTPMessage (case-insensitive .get)."""
    header = headers.get("Authorization", "") or ""
    match = _BEARER_RE.match(header.strip())
    if not match or not match.group(1).strip():
        return {"ok": False, "status": 401, "code": "UNAUTHENTICATED", "message": "Missing or malformed Authorization header."}
    token = match.group(1).strip()
    allow = _allowed_tokens()
    if allow is not None and token not in allow:
        return {"ok": False, "status": 403, "code": "FORBIDDEN", "message": "Token not recognized."}
    return {"ok": True, "principal": token}


def check_version(headers) -> dict:
    version = headers.get("A2A-Version")
    if version != "1.0":
        return {"ok": False, "status": 400, "code": "UNSUPPORTED_VERSION", "message": 'A2A-Version must be "1.0".'}
    return {"ok": True}


def check_content_type(headers) -> dict:
    ct = (headers.get("Content-Type") or "").split(";")[0].strip()
    if ct != "application/a2a+json":
        return {"ok": False, "status": 400, "code": "UNSUPPORTED_MEDIA_TYPE", "message": "Content-Type must be application/a2a+json."}
    return {"ok": True}
