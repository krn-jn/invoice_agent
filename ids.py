"""Pluggable AI decision layer.

Real provider: calls any OpenAI Chat-Completions-compatible endpoint using
only the standard library (urllib), so no extra pip packages are needed.
Works with hosted providers (OpenAI, Groq, together.ai, OpenRouter, etc. —
set AI_BASE_URL/AI_API_KEY/AI_MODEL) or a local model server such as
Ollama's OpenAI-compatible route (AI_BASE_URL=http://localhost:11434/v1,
no key needed). The whole batch is sent in one call, per the cost
requirement.

Offline fallback: a small regex/keyword heuristic used when no AI_BASE_URL
is configured, so the protocol layer is fully testable with zero network
access and zero cost. It is NOT a substitute for a real model in grading —
configure a real provider for actual document understanding.
"""
import json
import os
import re
import urllib.error
import urllib.request

ACTIONS = ["settle_invoice", "request_approval", "hold_invoice", "reject_duplicate", "open_exception"]

SYSTEM_PROMPT = """You are an accounts-payable decision engine. For each invoice package you are
given, choose EXACTLY ONE action from this fixed list:

- settle_invoice: valid, reconciled, and within autonomous authority.
- request_approval: commercially valid, but outside delegated authority.
- hold_invoice: payment pauses until a stated verification completes.
- reject_duplicate: the same commercial invoice was already paid.
- open_exception: material records conflict and need an exception workflow.

Rules:
- Base the decision only on the decisive paragraph/fact, not on cover sheets, archived
  examples, or training decoys included for distraction.
- Watch for negation ("not a duplicate", "no discrepancy found", etc.) — do not act on a
  keyword match alone, read the actual sentence.
- evidenceRefs must be the exact bracketed reference tokens (e.g. "[A-102]") copied
  verbatim from the decisive paragraph — do not invent references, and do not cite the
  cover sheet or archived/training examples.
- rationale must be 60-1500 characters, must name the chosen action, and must cite at
  least two of the evidenceRefs you returned.

Respond with ONLY a JSON array (no prose, no markdown fences). Each element:
{"packageId": "...", "action": "...", "facts": {"vendorName": "...", "invoiceNumber": "...",
"amountMinor": 12345, "currency": "ISO4217"}, "evidenceRefs": ["..."], "rationale": "..."}"""


def _call_chat_completions_api(base_url, api_key, model, packages, policy_revision):
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"policyRevision": policy_revision, "packages": packages})},
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"AI provider HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"AI provider request failed: {e}") from e

    parsed = json.loads(body)
    choices = parsed.get("choices") or []
    raw = (choices[0].get("message") or {}).get("content") if choices else None
    if not raw:
        raise RuntimeError("AI provider returned no content.")
    return _parse_model_json(raw)


def _parse_model_json(raw: str):
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned)
    cleaned = re.sub(r"```$", "", cleaned).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise RuntimeError("AI provider did not return a JSON array.")
    return parsed


# ---- Offline heuristic fallback ----

_EXCLUDE_LABEL_RE = re.compile(r"cover|archive|example|decoy|training", re.IGNORECASE)
_REF_RE = re.compile(r"\[[A-Za-z0-9][A-Za-z0-9_\-.]*\]")
_NEGATION_WORDS = {"not", "no", "never", "isn't", "wasn't", "without"}

_SIGNALS = [
    ("reject_duplicate", re.compile(r"(already paid|previously paid|\bduplicate\b)", re.IGNORECASE | re.DOTALL)),
    ("request_approval", re.compile(
        r"(exceeds?\b.{0,40}?\bauthority\b|requires?\b.{0,20}?\bapproval\b|approval limit|outside\b.{0,40}?\bauthority\b)",
        re.IGNORECASE | re.DOTALL,
    )),
    ("hold_invoice", re.compile(
        r"(\bhold\b|pending verification|awaiting confirmation|verification is\b.{0,20}?\brequired\b)",
        re.IGNORECASE | re.DOTALL,
    )),
    ("open_exception", re.compile(
        r"(discrepancy|conflict|mismatch|exception workflow|records?\b.{0,20}?\bconflict\b)",
        re.IGNORECASE | re.DOTALL,
    )),
]

_VENDOR_RE = re.compile(r"vendor(?:\s*name)?\s*:\s*([^\n,]+)", re.IGNORECASE)
_INVOICE_RE = re.compile(r"invoice\s*(?:number|no\.?|#)?\s*:?\s*([A-Za-z0-9\-]+)", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"(INR|USD|EUR|GBP)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE)


def _extract_eligible_text(pkg: dict):
    """Recursively collects string values, tagging which "document" they
    came from so cover-sheet/archive/decoy documents can be excluded."""
    eligible_chunks = []

    def is_excluded_doc(doc):
        label = f"{doc.get('kind', '')} {doc.get('docId', '')} {doc.get('title', '')}"
        return bool(_EXCLUDE_LABEL_RE.search(label))

    def walk(node, excluded):
        if isinstance(node, str):
            if not excluded:
                eligible_chunks.append(node)
            return
        if isinstance(node, list):
            for n in node:
                walk(n, excluded)
            return
        if isinstance(node, dict):
            now_excluded = excluded or is_excluded_doc(node)
            for k, v in node.items():
                if k == "packageId":
                    continue
                walk(v, now_excluded)

    rest = {k: v for k, v in (pkg or {}).items() if k != "packageId"}
    walk(rest, False)
    return "\n".join(eligible_chunks)


def _negated_nearby(text_lower: str, index: int, window: int = 4) -> bool:
    before = text_lower[max(0, index - 40):index]
    words = before.split()[-window:]
    return any(w in _NEGATION_WORDS for w in words)


def _heuristic_decision(pkg: dict) -> dict:
    eligible_text = _extract_eligible_text(pkg)
    lower = eligible_text.lower()

    chosen = "settle_invoice"
    for action, pattern in _SIGNALS:
        found = False
        for m in pattern.finditer(lower):
            if not _negated_nearby(lower, m.start()):
                found = True
                break
        if found:
            chosen = action
            break

    ref_matches = list(dict.fromkeys(_REF_RE.findall(eligible_text)))  # de-dupe, keep order
    evidence_refs = ref_matches[:3]

    vendor_match = _VENDOR_RE.search(eligible_text)
    invoice_match = _INVOICE_RE.search(eligible_text)
    amount_match = _AMOUNT_RE.search(eligible_text)

    currency = amount_match.group(1).upper() if amount_match else "INR"
    amount_minor = round(float(amount_match.group(2).replace(",", "")) * 100) if amount_match else 0

    rationale = (
        f"Action: {chosen}. Determined from the decisive package facts"
        + (f" referenced at {' and '.join(evidence_refs[:2])}" if evidence_refs else "")
        + ". This is a heuristic fallback decision made without a configured AI provider; "
        "configure AI_API_KEY/AI_BASE_URL for real document understanding."
    )
    rationale = rationale[:1500]
    if len(rationale) < 60:
        rationale = rationale.ljust(60, ".")

    return {
        "packageId": pkg.get("packageId"),
        "action": chosen,
        "facts": {
            "vendorName": vendor_match.group(1).strip() if vendor_match else "UNKNOWN",
            "invoiceNumber": invoice_match.group(1).strip() if invoice_match else "UNKNOWN",
            "amountMinor": amount_minor,
            "currency": currency,
        },
        "evidenceRefs": evidence_refs,
        "rationale": rationale,
    }


def get_decisions_for_packages(packages: list, policy_revision: str) -> list:
    base_url = os.environ.get("AI_BASE_URL")
    api_key = os.environ.get("AI_API_KEY")
    model = os.environ.get("AI_MODEL", "gpt-4o-mini")

    if base_url:
        return _call_chat_completions_api(base_url, api_key, model, packages, policy_revision)
    # Offline fallback — one "batch" pass, no network, zero cost.
    return [_heuristic_decision(pkg) for pkg in packages]
