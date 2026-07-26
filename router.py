"""Canonical JSON + hashing helpers used for message idempotency and the
package-content decision cache.

Python's json.dumps(..., sort_keys=True) already sorts dict keys
recursively at every nesting level (lists keep their order, which matters
for `packages` since order can be semantic), so we don't need a manual
recursive-sort step the way a hand-rolled JS version would.
"""
import hashlib
import json


def canonical_stringify(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_hash(value) -> str:
    return hashlib.sha256(canonical_stringify(value).encode("utf-8")).hexdigest()


def package_content_hash(pkg: dict) -> str:
    """Hash used for the package decision cache. `packageId` is stripped so
    identical package *content* delivered under a new batch/message/task
    namespace (e.g. a Check vs a Save run) still hits the cache."""
    content_only = dict(pkg or {})
    content_only.pop("packageId", None)
    return canonical_hash(content_only)


def message_content_hash(message: dict) -> str:
    """Hash used for (principal, messageId) idempotency. Only the `message`
    object is hashed; `configuration` is explicitly ignored per spec."""
    return canonical_hash(message)
