"""A minimal but real persistence layer. State is kept in memory for speed
and synchronously flushed to a JSON file on every mutation, so a process
restart does not lose Tasks, the idempotency index, or the decision cache.
Swap this module out for Postgres/Redis/etc. in a higher-concurrency
deployment without touching the protocol or decision layers — that
separation is the point.

Render note: the local filesystem is ephemeral across deploys/restarts
unless you attach a persistent disk. For grading-scale traffic within a
single running instance this file-backed store is sufficient; for
durability across redeploys, mount a Render Disk at DATA_DIR or swap in a
real database.
"""
import json
import os
import threading

from .mutex import KeyedMutex

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))
DATA_FILE = os.path.join(DATA_DIR, "store.json")


class Store:
    def __init__(self):
        self.tasks: dict = {}
        self.message_index: dict = {}
        self.decision_cache: dict = {}
        self.task_mutex = KeyedMutex()
        self.message_mutex = KeyedMutex()
        self._flush_lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.tasks = data.get("tasks", {})
            self.message_index = data.get("messageIndex", {})
            self.decision_cache = data.get("decisionCache", {})
        except (FileNotFoundError, json.JSONDecodeError):
            self.tasks = {}
            self.message_index = {}
            self.decision_cache = {}

    def _flush(self):
        with self._flush_lock:
            os.makedirs(DATA_DIR, exist_ok=True)
            snapshot = {
                "tasks": self.tasks,
                "messageIndex": self.message_index,
                "decisionCache": self.decision_cache,
            }
            tmp = DATA_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snapshot, f)
            os.replace(tmp, DATA_FILE)

    # ---- Tasks ----

    def save_task(self, task: dict) -> dict:
        self.tasks[task["id"]] = task
        self._flush()
        return task

    def get_task(self, task_id: str):
        return self.tasks.get(task_id)

    def list_tasks_for_principal(self, principal: str) -> list:
        return [t for t in self.tasks.values() if t.get("principal") == principal]

    # ---- Message idempotency ----

    @staticmethod
    def _message_key(principal: str, message_id: str) -> str:
        return f"{principal}::{message_id}"

    def get_message_record(self, principal: str, message_id: str):
        return self.message_index.get(self._message_key(principal, message_id))

    def put_message_record(self, principal: str, message_id: str, record: dict):
        self.message_index[self._message_key(principal, message_id)] = record
        self._flush()

    # ---- Package decision cache ----

    def get_cached_decision(self, content_hash: str):
        return self.decision_cache.get(content_hash)

    def put_cached_decision(self, content_hash: str, decision: dict):
        self.decision_cache[content_hash] = decision
        self._flush()


store = Store()
