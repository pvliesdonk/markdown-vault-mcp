"""Signed GitHub webhook deliveries, for the test modules that send one."""

from __future__ import annotations

import hashlib
import hmac
import json

#: Signs the deliveries the tests send; it is not a real secret.
GITHUB_SECRET = "not-a-real-secret"
PUSH_BODY = json.dumps({"ref": "refs/heads/main", "commits": []}).encode()


def github_headers(
    event: str = "push", *, body: bytes = PUSH_BODY, secret: str = GITHUB_SECRET
) -> dict[str, str]:
    """Return the headers GitHub sends with *body*, signed with *secret*."""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": f"sha256={digest}",
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": "delivery-1",
        "Content-Type": "application/json",
    }
