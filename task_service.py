from .agent_card import BATCH_MEDIA_TYPE, RESULTS_MEDIA_TYPE


def _err(message: str) -> dict:
    return {"ok": False, "message": message}


def _ok(value) -> dict:
    return {"ok": True, "value": value}


def validate_envelope(body) -> dict:
    if not isinstance(body, dict):
        return _err("Request body must be a JSON object.")
    message = body.get("message")
    if not isinstance(message, dict):
        return _err("message is required.")
    if not isinstance(message.get("messageId"), str) or not message.get("messageId"):
        return _err("message.messageId is required.")
    if message.get("role") != "ROLE_USER":
        return _err("message.role must be ROLE_USER.")
    parts = message.get("parts")
    if not isinstance(parts, list) or len(parts) != 1:
        return _err("message.parts must contain exactly one Part.")
    part = parts[0]
    if not isinstance(part, dict) or not isinstance(part.get("mediaType"), str) or not isinstance(part.get("data"), dict):
        return _err("message.parts[0] must have a mediaType and object data.")
    if part["mediaType"] not in (BATCH_MEDIA_TYPE, RESULTS_MEDIA_TYPE):
        return _err(f"Unsupported part mediaType: {part['mediaType']}")
    return _ok({"message": message, "part": part})


def validate_batch_payload(data: dict) -> dict:
    if not isinstance(data.get("batchId"), str) or not data.get("batchId"):
        return _err("batchId is required.")
    if not isinstance(data.get("policyRevision"), str) or not data.get("policyRevision"):
        return _err("policyRevision is required.")
    packages = data.get("packages")
    if not isinstance(packages, list) or len(packages) == 0:
        return _err("packages must be a nonempty array.")
    seen = set()
    for pkg in packages:
        if not isinstance(pkg, dict) or not isinstance(pkg.get("packageId"), str) or not pkg.get("packageId"):
            return _err("Every package needs a packageId.")
        if pkg["packageId"] in seen:
            return _err(f"Duplicate packageId in batch: {pkg['packageId']}")
        seen.add(pkg["packageId"])
    return _ok(data)


def validate_results_payload(data: dict) -> dict:
    if not isinstance(data.get("batchId"), str) or not data.get("batchId"):
        return _err("batchId is required.")
    results = data.get("results")
    if not isinstance(results, list) or len(results) == 0:
        return _err("results must be a nonempty array.")
    for r in results:
        if not isinstance(r, dict) or not isinstance(r.get("packageId"), str) or not isinstance(r.get("actionId"), str) or not isinstance(r.get("action"), str):
            return _err("Each result needs packageId, actionId, and action.")
        if r.get("outcome") not in ("ACCEPTED", "REJECTED"):
            return _err("outcome must be ACCEPTED or REJECTED.")
        if not isinstance(r.get("receiptNonce"), str) or not r.get("receiptNonce"):
            return _err("receiptNonce is required.")
    return _ok(data)
