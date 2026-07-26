from .agent_card import BATCH_MEDIA_TYPE, PROPOSALS_MEDIA_TYPE, RECEIPTS_MEDIA_TYPE, RESULTS_MEDIA_TYPE
from .canonical_json import message_content_hash
from .decision_engine import decide_for_packages
from .ids import new_action_id, new_context_id, new_task_id
from .schema import validate_batch_payload, validate_envelope, validate_results_payload
from .store import store


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _is_owner(task, principal) -> bool:
    return bool(task) and task.get("principal") == principal


def _not_found() -> ServiceError:
    # Deliberately generic — never confirms or denies existence of another
    # principal's task.
    return ServiceError(404, "NOT_FOUND", "Task not found.")


# ---------------------------------------------------------------------
# message:send
# ---------------------------------------------------------------------

def handle_message_send(principal: str, body: dict) -> dict:
    envelope = validate_envelope(body)
    if not envelope["ok"]:
        raise ServiceError(400, "INVALID_ARGUMENT", envelope["message"])
    message = envelope["value"]["message"]
    part = envelope["value"]["part"]

    content_hash = message_content_hash(message)

    # Idempotency: same (principal, messageId) seen before.
    existing_record = store.get_message_record(principal, message["messageId"])
    if existing_record:
        return _replay_or_conflict(principal, message, existing_record, content_hash)

    # Serialize concurrent identical sends of a brand-new messageId so two
    # racing requests don't both run the model / mutate twice.
    def _do():
        # Re-check inside the lock in case a racer just finished.
        race_record = store.get_message_record(principal, message["messageId"])
        if race_record:
            return _replay_or_conflict(principal, message, race_record, content_hash)

        if part["mediaType"] == BATCH_MEDIA_TYPE:
            task = _handle_initial_batch(principal, message, part["data"])
        elif part["mediaType"] == RESULTS_MEDIA_TYPE:
            task = _handle_results_continuation(principal, message, part["data"])
        else:
            raise ServiceError(400, "INVALID_ARGUMENT", f"Unsupported part mediaType: {part['mediaType']}")

        store.put_message_record(principal, message["messageId"], {"taskId": task["id"], "contentHash": content_hash})
        return task

    return store.message_mutex.with_lock(f"{principal}::{message['messageId']}", _do)


def _replay_or_conflict(principal, message, record, content_hash) -> dict:
    if record["contentHash"] != content_hash:
        raise ServiceError(409, "IDEMPOTENCY_CONFLICT", "messageId was already used with different message content.")
    task = store.get_task(record["taskId"])
    if not task or not _is_owner(task, principal):
        raise _not_found()
    return task


def _handle_initial_batch(principal: str, message: dict, raw_data: dict) -> dict:
    validated = validate_batch_payload(raw_data)
    if not validated["ok"]:
        raise ServiceError(400, "INVALID_ARGUMENT", validated["message"])
    data = validated["value"]

    task_id = new_task_id()
    context_id = new_context_id()

    decisions = decide_for_packages(data["packages"], data["policyRevision"])

    proposals = []
    for decision in decisions:
        proposals.append({
            "packageId": decision["packageId"],
            "actionId": new_action_id(),
            "action": decision["action"],
            "facts": decision["facts"],
            "evidenceRefs": decision["evidenceRefs"],
            "rationale": decision["rationale"],
        })

    action_ids = set()
    for p in proposals:
        if p["actionId"] in action_ids:
            raise ServiceError(500, "INTERNAL", "actionId collision.")
        action_ids.add(p["actionId"])

    task = {
        "id": task_id,
        "contextId": context_id,
        "principal": principal,
        "batchId": data["batchId"],
        "policyRevision": data["policyRevision"],
        "state": "TASK_STATE_INPUT_REQUIRED",
        "history": [message],
        "artifacts": [
            {
                "artifactId": f"artifact-proposals-{task_id}",
                "parts": [
                    {"mediaType": PROPOSALS_MEDIA_TYPE, "data": {"batchId": data["batchId"], "proposals": proposals}}
                ],
            }
        ],
        # Internal bookkeeping index, stripped before any external response.
        "_proposalsByPackageId": {p["packageId"]: p for p in proposals},
    }

    store.save_task(task)
    return task


def _handle_results_continuation(principal: str, message: dict, raw_data: dict) -> dict:
    task_id = message.get("taskId")
    context_id = message.get("contextId")
    if not isinstance(task_id, str) or not task_id:
        raise ServiceError(400, "INVALID_ARGUMENT", "taskId is required for a result continuation.")
    if not isinstance(context_id, str) or not context_id:
        raise ServiceError(400, "INVALID_ARGUMENT", "contextId is required for a result continuation.")

    validated = validate_results_payload(raw_data)
    if not validated["ok"]:
        raise ServiceError(400, "INVALID_ARGUMENT", validated["message"])
    data = validated["value"]

    def _do():
        task = store.get_task(task_id)
        if not task or not _is_owner(task, principal):
            raise _not_found()

        if task["contextId"] != context_id:
            raise ServiceError(409, "CONTINUATION_MISMATCH", "contextId does not match the stored task.")
        if task["batchId"] != data["batchId"]:
            raise ServiceError(409, "CONTINUATION_MISMATCH", "batchId does not match the stored task.")

        if task["state"] in ("TASK_STATE_COMPLETED", "TASK_STATE_CANCELED"):
            # Terminal replay of a *new* message on an already-terminal task
            # is rejected; identical-message replay was already handled by
            # the messageId idempotency check before we got here.
            raise ServiceError(409, "TASK_ALREADY_TERMINAL", "Task is already terminal.")

        proposals_by_id = task["_proposalsByPackageId"]

        # Validate every result matches a stored proposal exactly before
        # accepting the continuation at all.
        for r in data["results"]:
            proposal = proposals_by_id.get(r["packageId"])
            if not proposal or proposal["actionId"] != r["actionId"] or proposal["action"] != r["action"]:
                raise ServiceError(
                    409,
                    "CONTINUATION_MISMATCH",
                    "A result does not match a stored proposal (package, actionId, or action).",
                )

        executions = []
        for r in data["results"]:
            if r["outcome"] == "ACCEPTED":
                proposal = proposals_by_id[r["packageId"]]
                executions.append({
                    "packageId": proposal["packageId"],
                    "actionId": proposal["actionId"],
                    "action": proposal["action"],
                    "receiptNonce": r["receiptNonce"],
                    "facts": proposal["facts"],
                    "evidenceRefs": proposal["evidenceRefs"],
                })

        task["history"].append(message)
        task["artifacts"].append({
            "artifactId": f"artifact-receipts-{task_id}",
            "parts": [
                {"mediaType": RECEIPTS_MEDIA_TYPE, "data": {"batchId": task["batchId"], "executions": executions}}
            ],
        })
        task["state"] = "TASK_STATE_COMPLETED"

        store.save_task(task)
        return task

    return store.task_mutex.with_lock(task_id, _do)


# ---------------------------------------------------------------------
# tasks/{id}, tasks, tasks/{id}:cancel
# ---------------------------------------------------------------------

def get_task_for_principal(principal: str, task_id: str) -> dict:
    task = store.get_task(task_id)
    if not task or not _is_owner(task, principal):
        raise _not_found()
    return task


def list_tasks_for_principal(principal: str) -> list:
    return store.list_tasks_for_principal(principal)


def cancel_task(principal: str, task_id: str) -> dict:
    def _do():
        task = store.get_task(task_id)
        if not task or not _is_owner(task, principal):
            raise _not_found()

        if task["state"] in ("TASK_STATE_COMPLETED", "TASK_STATE_CANCELED"):
            raise ServiceError(409, "TASK_ALREADY_TERMINAL", "Task is already terminal.")

        task["state"] = "TASK_STATE_CANCELED"
        store.save_task(task)
        return task

    return store.task_mutex.with_lock(task_id, _do)


def to_public_task(task: dict) -> dict:
    """Strip internal bookkeeping fields before any Task is serialized out."""
    return {k: v for k, v in task.items() if k != "_proposalsByPackageId"}
