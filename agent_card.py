import json
import re
from urllib.parse import urlsplit

from .agent_card import build_agent_card
from .auth import authenticate, check_content_type, check_version
from .task_service import (
    ServiceError,
    cancel_task,
    get_task_for_principal,
    handle_message_send,
    list_tasks_for_principal,
    to_public_task,
)

MAX_RESPONSE_BYTES = 512 * 1024  # 512 KiB
MAX_REQUEST_BYTES = 8 * 1024 * 1024


def _escape_re(s: str) -> str:
    return re.sub(r"([.*+?^${}()|\[\]\\])", r"\\\1", s)


class Router:
    """Framework-agnostic route dispatch. build_agent_card/basePath depend on
    the exact public base URL submitted, so this is constructed once at
    server start with that URL baked in."""

    def __init__(self, public_base_url: str):
        self.public_base_url = public_base_url
        self.base_path = urlsplit(public_base_url).path.rstrip("/")  # e.g. "/a2a"
        self._cancel_re = re.compile(rf"^{_escape_re(self.base_path)}/tasks/([^/]+):cancel$")
        self._task_by_id_re = re.compile(rf"^{_escape_re(self.base_path)}/tasks/([^/]+)$")

    def handle(self, method: str, path: str, headers, body_reader) -> tuple[int, dict]:
        """Returns (status, json_body). body_reader is a zero-arg callable
        that reads and returns the raw request body bytes, called lazily
        only for requests that need one."""
        try:
            pathname = urlsplit(path).path

            if method == "GET" and pathname == "/.well-known/agent-card.json":
                return 200, build_agent_card(self.public_base_url)

            version_check = check_version(headers)
            if not version_check["ok"]:
                return version_check["status"], _error(version_check["code"], version_check["message"])

            auth_result = authenticate(headers)
            if not auth_result["ok"]:
                return auth_result["status"], _error(auth_result["code"], auth_result["message"])
            principal = auth_result["principal"]

            if method == "POST" and pathname == f"{self.base_path}/message:send":
                ct_check = check_content_type(headers)
                if not ct_check["ok"]:
                    return ct_check["status"], _error(ct_check["code"], ct_check["message"])

                raw = body_reader()
                try:
                    body = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    return 400, _error("INVALID_ARGUMENT", "Malformed JSON body.")

                task = handle_message_send(principal, body)
                return 200, {"task": to_public_task(task)}

            if method == "GET" and pathname == f"{self.base_path}/tasks":
                tasks = [to_public_task(t) for t in list_tasks_for_principal(principal)]
                return 200, {"tasks": tasks}

            cancel_match = self._cancel_re.match(pathname)
            if method == "POST" and cancel_match:
                task_id = cancel_match.group(1)
                task = cancel_task(principal, task_id)
                return 200, to_public_task(task)

            task_match = self._task_by_id_re.match(pathname)
            if method == "GET" and task_match:
                task_id = task_match.group(1)
                task = get_task_for_principal(principal, task_id)
                return 200, to_public_task(task)

            return 404, _error("NOT_FOUND", "No such route.")
        except ServiceError as e:
            return e.status, _error(e.code, e.message)
        except Exception as e:  # noqa: BLE001
            print(f"Unhandled error: {e}")
            return 500, _error("INTERNAL", "Internal server error.")


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}

