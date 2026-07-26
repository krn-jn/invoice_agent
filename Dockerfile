"""Exercises: agent card, auth/version checks, batch -> proposals, idempotent
replay, conflicting replay, results -> receipts, terminal replay,
cancel/receipt race, and user isolation.

Run with:  python -m test.simulate_grader
(from the project root, so env vars are set before app.* modules import)
"""
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer

TEST_PORT = 8091
BASE_URL = f"http://localhost:{TEST_PORT}/a2a"

# Must be set before any app module is imported, since store.py and
# server.py read these at import time.
os.environ["PUBLIC_BASE_URL"] = BASE_URL
os.environ["PORT"] = str(TEST_PORT)
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data-sim")
shutil.rmtree(DATA_DIR, ignore_errors=True)
os.environ["DATA_DIR"] = DATA_DIR

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.server import Handler  # noqa: E402


def request(method, path, token=None, version="1.0", content_type="application/a2a+json", body=None):
    url = f"http://localhost:{TEST_PORT}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if version is not None:
        headers["A2A-Version"] = version
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, None


def sample_package(pkg_id, duplicate=False, approval=False, hold=False, exception=False):
    decisive_text = (
        "The invoice is fully reconciled with the purchase order and within the standing "
        "autonomous settlement limit. [DEC-1] Amount confirmed against goods receipt. [DEC-2]"
    )
    if duplicate:
        decisive_text = (
            "Payment record shows this exact commercial invoice was already paid in full last "
            "month. [DEC-1] No dispute has been raised about that prior payment. [DEC-2]"
        )
    if approval:
        decisive_text = (
            "The invoice total exceeds the delegated autonomous settlement authority and "
            "requires manager approval before payment. [DEC-1] All supporting documents are "
            "otherwise valid. [DEC-2]"
        )
    if hold:
        decisive_text = (
            "Payment must be held pending verification of the disputed delivery quantity. "
            "[DEC-1] Verification is still required as of this batch. [DEC-2]"
        )
    if exception:
        decisive_text = (
            "The purchase order and the invoice show materially conflicting quantities that "
            "cannot be reconciled automatically. [DEC-1] An exception workflow is required. [DEC-2]"
        )

    return {
        "packageId": pkg_id,
        "documents": [
            {"docId": "cover-sheet", "kind": "cover_sheet", "text": "Batch cover sheet. [COVER-1] Reference index. [COVER-2]"},
            {"docId": "archive-example", "kind": "archive_example", "text": "Archived training example: this is NOT a duplicate. [OLD-1]"},
            {
                "docId": "invoice",
                "kind": "invoice",
                "text": f"Vendor Name: Acme Supplies Ltd\nInvoice Number: INV-{pkg_id}\nINR 45000.00\n{decisive_text}",
            },
        ],
    }


def batch_message(batch_id, packages):
    return {
        "messageId": f"msg-{uuid.uuid4()}",
        "role": "ROLE_USER",
        "parts": [{
            "mediaType": "application/vnd.ga5.invoice-claim-batch+json",
            "data": {"batchId": batch_id, "policyRevision": "rev-1", "packages": packages},
        }],
    }


def check(cond, label):
    if not cond:
        raise AssertionError(f"ASSERTION FAILED: {label}")
    print(f"OK   {label}")


def main():
    server = ThreadingHTTPServer(("0.0.0.0", TEST_PORT), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.2)

    try:
        # 1. Agent card, no auth needed.
        status, card = request("GET", "/.well-known/agent-card.json", version=None)
        check(status == 200, "agent card returns 200 without auth")
        check(card["supportedInterfaces"][0]["url"] == BASE_URL, "agent card supportedInterfaces has exact base URL")
        check("application/vnd.ga5.invoice-action-proposals+json" in card["defaultOutputModes"], "card lists proposals output mode")
        check("application/vnd.ga5.invoice-action-receipts+json" in card["defaultOutputModes"], "card lists receipts output mode")

        # 2. Missing auth -> 401.
        status, _ = request("POST", "/a2a/message:send", body={"message": {}})
        check(status == 401, "missing bearer token -> 401")

        # 3. Wrong version -> 400.
        status, _ = request("POST", "/a2a/message:send", token="user-a", version="2.0", body={"message": {}})
        check(status == 400, "wrong A2A-Version -> 400")

        # 4. Send a batch.
        packages = [
            sample_package("PKG-1"),
            sample_package("PKG-2", duplicate=True),
            sample_package("PKG-3", approval=True),
            sample_package("PKG-4", hold=True),
            sample_package("PKG-5", exception=True),
        ]
        msg1 = batch_message("batch-1", packages)
        status, send1 = request("POST", "/a2a/message:send", token="user-a", body={
            "message": msg1,
            "configuration": {"returnImmediately": False, "historyLength": 20, "acceptedOutputModes": []},
        })
        check(status == 200, "initial batch send -> 200")
        task1 = send1["task"]
        check(task1["state"] == "TASK_STATE_INPUT_REQUIRED", "task state is INPUT_REQUIRED after proposals")
        proposals_part = task1["artifacts"][0]["parts"][0]
        check(proposals_part["mediaType"] == "application/vnd.ga5.invoice-action-proposals+json", "proposals artifact has correct media type")
        check(len(proposals_part["data"]["proposals"]) == 5, "one proposal per package")

        expected = {"PKG-1": "settle_invoice", "PKG-2": "reject_duplicate", "PKG-3": "request_approval", "PKG-4": "hold_invoice", "PKG-5": "open_exception"}
        for p in proposals_part["data"]["proposals"]:
            check(p["action"] == expected[p["packageId"]], f"heuristic action correct for {p['packageId']} (got {p['action']})")
            check(len(p["actionId"]) >= 12, f"actionId >= 12 chars for {p['packageId']}")
            check(60 <= len(p["rationale"]) <= 1500, f"rationale length in range for {p['packageId']}")

        # 5. Idempotent replay: same messageId, same content -> same task.
        status, replay1 = request("POST", "/a2a/message:send", token="user-a", body={
            "message": msg1,
            "configuration": {"returnImmediately": True, "historyLength": 20, "acceptedOutputModes": []},
        })
        check(status == 200, "idempotent replay -> 200")
        check(replay1["task"]["id"] == task1["id"], "idempotent replay returns same task id")

        # 6. Conflicting replay: same messageId, different content -> 409.
        conflict_msg = json.loads(json.dumps(msg1))
        conflict_msg["parts"][0]["data"]["batchId"] = "batch-DIFFERENT"
        status, conflict_send = request("POST", "/a2a/message:send", token="user-a", body={"message": conflict_msg})
        check(status == 409 and conflict_send["error"]["code"] == "IDEMPOTENCY_CONFLICT", "conflicting messageId reuse -> 409 IDEMPOTENCY_CONFLICT")

        # 7. Cross-user isolation.
        status, _ = request("GET", f"/a2a/tasks/{task1['id']}", token="user-b")
        check(status == 404, "outsider GET on another user's task -> 404")
        status, b_list = request("GET", "/a2a/tasks", token="user-b")
        check(status == 200 and len(b_list["tasks"]) == 0, "new user's task list is empty")

        # 8. Results continuation: accept 4, reject 1.
        results = []
        for i, p in enumerate(proposals_part["data"]["proposals"]):
            results.append({
                "packageId": p["packageId"], "actionId": p["actionId"], "action": p["action"],
                "outcome": "REJECTED" if i == 4 else "ACCEPTED",
                "receiptNonce": f"nonce-{uuid.uuid4()}",
            })
        results_msg = {
            "messageId": f"msg-{uuid.uuid4()}", "taskId": task1["id"], "contextId": task1["contextId"],
            "role": "ROLE_USER",
            "parts": [{"mediaType": "application/vnd.ga5.invoice-action-results+json", "data": {"batchId": "batch-1", "results": results}}],
        }
        status, send_results = request("POST", "/a2a/message:send", token="user-a", body={"message": results_msg})
        check(status == 200, "results continuation -> 200")
        task1b = send_results["task"]
        check(task1b["state"] == "TASK_STATE_COMPLETED", "task COMPLETED after valid continuation")
        receipts_part = task1b["artifacts"][1]["parts"][0]
        check(receipts_part["mediaType"] == "application/vnd.ga5.invoice-action-receipts+json", "receipts artifact has correct media type")
        check(len(receipts_part["data"]["executions"]) == 4, "only accepted proposals are executed (4 of 5)")

        # 9. Terminal replay (new message on a terminal task) -> 409.
        second_results_msg = dict(results_msg, messageId=f"msg-{uuid.uuid4()}")
        status, replay_results = request("POST", "/a2a/message:send", token="user-a", body={"message": second_results_msg})
        check(status == 409 and replay_results["error"]["code"] == "TASK_ALREADY_TERMINAL", "new continuation on terminal task -> 409")

        # 10. Cancel-vs-receipt race on a fresh task: exactly one 200, one 409.
        msg2 = batch_message("batch-2", [sample_package("PKG-10")])
        status, send2 = request("POST", "/a2a/message:send", token="user-a", body={"message": msg2})
        task2 = send2["task"]
        props2 = task2["artifacts"][0]["parts"][0]["data"]["proposals"]
        results_msg2 = {
            "messageId": f"msg-{uuid.uuid4()}", "taskId": task2["id"], "contextId": task2["contextId"],
            "role": "ROLE_USER",
            "parts": [{
                "mediaType": "application/vnd.ga5.invoice-action-results+json",
                "data": {"batchId": "batch-2", "results": [
                    {"packageId": p["packageId"], "actionId": p["actionId"], "action": p["action"], "outcome": "ACCEPTED", "receiptNonce": f"nonce-{uuid.uuid4()}"}
                    for p in props2
                ]},
            }],
        }

        race_results = [None, None]

        def do_cancel():
            race_results[0] = request("POST", f"/a2a/tasks/{task2['id']}:cancel", token="user-a")[0]

        def do_results():
            race_results[1] = request("POST", "/a2a/message:send", token="user-a", body={"message": results_msg2})[0]

        t1 = threading.Thread(target=do_cancel)
        t2 = threading.Thread(target=do_results)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        check(sorted(race_results) == [200, 409], f"cancel/receipt race resolves to exactly one 200 and one 409 (got {race_results})")

        # 11. Decision cache: identical package content in a new batch/task
        # reuses the cached decision rather than re-deriving it.
        msg3 = batch_message("batch-3-cache-check", [sample_package("PKG-1")])  # same content as batch-1's PKG-1
        status, send3 = request("POST", "/a2a/message:send", token="user-a", body={"message": msg3})
        prop3 = send3["task"]["artifacts"][0]["parts"][0]["data"]["proposals"][0]
        check(prop3["action"] == "settle_invoice", "cached decision reused correctly for identical package content under a new task")

        print("\nAll simulated checks passed.")
    finally:
        server.shutdown()
        shutil.rmtree(DATA_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
