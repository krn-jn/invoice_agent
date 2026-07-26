import secrets
import uuid


def new_task_id() -> str:
    return f"task-{uuid.uuid4()}"


def new_context_id() -> str:
    return f"ctx-{uuid.uuid4()}"


def new_action_id() -> str:
    # Must be a durable, unique id of at least 12 characters.
    return f"act-{secrets.token_hex(10)}"  # "act-" + 20 hex chars = 24 chars
