from .ai_provider import ACTIONS, get_decisions_for_packages
from .canonical_json import package_content_hash
from .store import store


def _validate_decision(decision, pkg) -> str | None:
    if not isinstance(decision, dict):
        return "Decision is not an object."
    if decision.get("packageId") != pkg.get("packageId"):
        return "packageId mismatch."
    if decision.get("action") not in ACTIONS:
        return f"Invalid action: {decision.get('action')}"
    facts = decision.get("facts") or {}
    if not isinstance(facts.get("vendorName"), str) or not facts.get("vendorName"):
        return "Missing facts.vendorName."
    if not isinstance(facts.get("invoiceNumber"), str) or not facts.get("invoiceNumber"):
        return "Missing facts.invoiceNumber."
    if not isinstance(facts.get("amountMinor"), (int, float)) or isinstance(facts.get("amountMinor"), bool):
        return "Missing/invalid facts.amountMinor."
    if not isinstance(facts.get("currency"), str) or not facts.get("currency"):
        return "Missing facts.currency."
    evidence_refs = decision.get("evidenceRefs")
    if not isinstance(evidence_refs, list) or len(evidence_refs) == 0:
        return "Missing evidenceRefs."
    rationale = decision.get("rationale")
    if not isinstance(rationale, str) or not (60 <= len(rationale) <= 1500):
        return "rationale must be 60-1500 characters."
    return None


def _safe_fallback_decision(pkg, reason) -> dict:
    """Fail closed into the most conservative, human-reviewed action rather
    than silently settling a package the model couldn't parse."""
    rationale = (
        f"Action: open_exception. Automated decision could not be validated ({reason}); "
        "routed to manual exception review rather than risk an incorrect autonomous action. "
        "See [UNVALIDATED] and [UNVALIDATED]."
    )[:1500]
    return {
        "packageId": pkg.get("packageId"),
        "action": "open_exception",
        "facts": {"vendorName": "UNKNOWN", "invoiceNumber": "UNKNOWN", "amountMinor": 0, "currency": "INR"},
        "evidenceRefs": ["[UNVALIDATED]"],
        "rationale": rationale,
    }


def decide_for_packages(packages: list, policy_revision: str) -> list:
    """Resolves one proposal decision per package, using the content-addressed
    cache first and issuing exactly one batched AI call for whatever remains
    uncached."""
    hashes = [package_content_hash(pkg) for pkg in packages]
    uncached_packages = []
    uncached_idx = []

    for i, pkg in enumerate(packages):
        if store.get_cached_decision(hashes[i]) is None:
            uncached_packages.append(pkg)
            uncached_idx.append(i)

    results = [None] * len(packages)
    for i, pkg in enumerate(packages):
        cached = store.get_cached_decision(hashes[i])
        if cached is not None:
            merged = dict(cached)
            merged["packageId"] = pkg.get("packageId")
            results[i] = merged

    if uncached_packages:
        error = None
        try:
            raw = get_decisions_for_packages(uncached_packages, policy_revision)
        except Exception as e:  # noqa: BLE001 - deliberately broad; any AI failure fails closed below
            raw = []
            error = str(e)

        by_id = {d.get("packageId"): d for d in raw if isinstance(d, dict)}

        for j, pkg in enumerate(uncached_packages):
            idx = uncached_idx[j]
            decision = by_id.get(pkg.get("packageId"))
            err = _validate_decision(decision, pkg) if decision else (error or "No decision returned for this package.")
            final_decision = _safe_fallback_decision(pkg, err) if err else decision
            results[idx] = final_decision
            cacheable = {k: v for k, v in final_decision.items() if k != "packageId"}
            store.put_cached_decision(hashes[idx], cacheable)

    return results
