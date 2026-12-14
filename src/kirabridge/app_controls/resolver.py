"""Bounded AX reads and one-shot navigation through existing MCP operations."""

import hashlib
import plistlib
import unicodedata
import uuid
from pathlib import Path

from .profiles import LOGIC_DE, LOGIC_EN, QUICKTIME


class Unresolved(Exception):
    """Stable reason only. Never include window contents or raw AX responses."""


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).rstrip(".: ").casefold()


def one(items):
    items = list(items)
    if len(items) != 1:
        raise Unresolved("ambiguous" if items else "not_found")
    return items[0]


def named(nodes, role, titles=()):
    for node in nodes:
        if node["role"] != role:
            continue
        if titles and node.get("title_truncated"):
            raise Unresolved("incomplete")
        if not titles or normalize(node["title"]) in map(normalize, titles):
            yield node


def version(app):
    with (Path(app["app_path"]) / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    return info["CFBundleIdentifier"], info["CFBundleShortVersionString"], info["CFBundleVersion"]


class Resolver:
    def __init__(self, call):
        self.call = call
        self.worker = {}
        self.remaining = 120
        self.action_id = None

    async def read(self, operation, **args):
        if self.remaining <= 0:
            raise Unresolved("incomplete")
        self.remaining -= 1
        response = await self.call(
            "read_query",
            {
                "query": {
                    "operation": "native.read",
                    "native_operation": operation,
                    "arguments": args,
                    "max_bytes": 524288,
                }
            },
        )
        return response["result"]

    async def bind(self, profile):
        catalog = await self.read("apps.list", limit=1000)
        if not catalog["eof"]:
            raise Unresolved("incomplete")
        app = one(a for a in catalog["applications"] if a["bundle_id"] == profile.bundle)
        bundle, self.version, self.build = version(app)
        self.reference_build = (self.version, self.build) == (profile.version, profile.build)
        if bundle != profile.bundle or (not self.reference_build and profile != QUICKTIME):
            raise Unresolved("unsupported_version")
        self.profile = profile
        self.target = dict(pid=app["pid"], expected_started_at=app["started_at"])
        self.path = app["app_path"]

    async def inspect(self, token=None, **args):
        if token:
            args.update(element_token=token, **self.worker)
        result = await self.read("accessibility.inspect", **self.target, **args)
        app = result["application"]
        worker = {k: result[k] for k in ("helper_pid", "worker_generation")}
        if (
            app["pid"] != self.target["pid"]
            or app["started_at"] != self.target["expected_started_at"]
            or app["bundle_id"] != self.profile.bundle
            or app["app_path"] != self.path
            or (token and token != result["element_token"])
            or (self.worker and self.worker != worker)
        ):
            raise Unresolved("changed")
        self.worker = worker
        return result

    async def children(self, token=None, revision=None):
        page = await self.inspect(token, limit=250, max_value_chars=1)
        if revision is not None and revision != page["element"]["revision"]:
            raise Unresolved("changed")
        result = list(page["children"])
        while not page["eof"]:
            page = await self.inspect(
                page["element_token"],
                limit=250,
                max_value_chars=1,
                offset=page["next_offset"],
                expected_revision=page["revision"],
            )
            result.extend(page["children"])
        if len(result) != page["total_children"]:
            raise Unresolved("incomplete")
        return result

    async def follow(self, steps):
        token = None
        for role, titles in steps:
            node = one(named(await self.children(token), role, titles))
            token = node["element_token"]
        return node

    async def press_audio(self):
        if self.action_id or self.profile not in (LOGIC_DE, LOGIC_EN):
            raise Unresolved("navigation_unavailable")
        item = await self.follow(self.profile.menu)
        fresh = await self.inspect(item["element_token"])
        if (
            fresh["element"]["revision"] != item["revision"]
            or not item.get("enabled")
            or "AXPress" not in item.get("actions", [])
            or item.get("secure_value_redacted")
        ):
            raise Unresolved("changed")
        self.action_id = "kb-audio-" + uuid.uuid4().hex
        task = await self.call(
            "task_request",
            {
                "request": {
                    "operation": "accessibility.action",
                    "task_id": self.action_id,
                    "idempotency_key": self.action_id,
                    "arguments": {
                        **self.target,
                        **self.worker,
                        "element_token": item["element_token"],
                        "expected_revision": item["revision"],
                        "action": "press",
                    },
                }
            },
        )
        if task.get("state") != "completed":
            raise Unresolved("navigation_" + task.get("state", "unknown"))

    async def subtree(self, root):
        """Expand only cut edges. A missing sibling could hide a second match."""
        pending = [(root, None)]
        nodes = {}
        while pending:
            anchor, parent = pending.pop()
            token = anchor["element_token"]
            if token in nodes:
                raise Unresolved("changed")
            tree = (
                await self.inspect(
                    token, max_depth=32, max_nodes=512, max_tree_bytes=500000, tree_budget_ms=5000
                )
            )["tree"]
            rows = tree["nodes"]
            if not rows or rows[0]["element_token"] != token or len(rows) != tree["node_count"]:
                raise Unresolved("incomplete")
            if rows[0]["revision"] != anchor["revision"]:
                raise Unresolved("changed")
            rows[0] = dict(rows[0], parent_token=parent)
            cuts = []
            for row in rows:
                key = row["element_token"]
                if key in nodes or (key != token and row["parent_token"] not in nodes):
                    raise Unresolved("changed")
                nodes[key] = row
                if row["children_truncated"]:
                    cuts.append(row)
            if not tree["complete"] and not cuts:
                raise Unresolved("incomplete")
            for row in cuts:
                key = row["element_token"]
                children = await self.children(key, row["revision"])
                known = {k for k, n in nodes.items() if n["parent_token"] == key}
                if (
                    len(children) != row["children_total"]
                    or not known.issubset(c["element_token"] for c in children)
                    or any(
                        c["revision"] != nodes[c["element_token"]]["revision"]
                        for c in children
                        if c["element_token"] in known
                    )
                ):
                    raise Unresolved("changed")
                pending.extend((c, key) for c in children if c["element_token"] not in known)
            if len(nodes) + len(pending) > 2048:
                raise Unresolved("incomplete")
        return nodes

    async def text(self, node):
        if node.get("secure_value_redacted") is not False:
            raise Unresolved("incomplete")
        parts = []
        cursor = {}
        while True:
            page = await self.inspect(node["element_token"], max_value_chars=8192, **cursor)
            if page["element"]["revision"] != node["revision"]:
                raise Unresolved("changed")
            if (
                "value" not in page
                or page.get("value_offset") != cursor.get("value_offset", 0)
                or not isinstance(page["value"], str)
            ):
                raise Unresolved("incomplete")
            parts.append(page["value"])
            if page.get("value_eof") is True:
                break
            if page.get("value_next_offset", 0) <= page["value_offset"]:
                raise Unresolved("incomplete")
            cursor = dict(
                value_offset=page["value_next_offset"], expected_revision=page["revision"]
            )
        value = "".join(parts)
        if hashlib.sha256(value.encode()).hexdigest() != node.get("value_sha256"):
            raise Unresolved("changed")
        return value
