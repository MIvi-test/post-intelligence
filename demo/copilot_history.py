"""Persistent, account and permission scoped Copilot exchanges."""
import hashlib
import json
from uuid import uuid4

from backend.database import install_schema, write_transaction
from demo.energy_web import REQUEST_ACTOR
from demo.energy_workflow import _encode

_SCHEMA = """
CREATE TABLE IF NOT EXISTS copilot_history (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, scope TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), question TEXT NOT NULL,
    answer JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS copilot_history_owner ON copilot_history (owner, scope, created_at DESC);
"""


class CopilotHistory:
    def __init__(self, web):
        self.web = web
        with web.database.connect() as db:
            install_schema(db, _SCHEMA)

    def identity(self):
        self.web._require("energy.read")
        actor = REQUEST_ACTOR.get()
        owner = f"user:{actor.username}" if actor else "local-demo"
        # Aggregate answers may cover every accessible office. A changed role,
        # permission set or scope must never reveal an earlier aggregate.
        scope = {"offices": sorted(row["id"] for row in self.web._scoped_offices("energy.read")),
                 "role": actor.role if actor else None,
                 "office_id": actor.office_id if actor else None,
                 "region_id": actor.region_id if actor else None,
                 "permissions": sorted(actor.permissions) if actor else []}
        digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        return owner, digest

    def save(self, payload, answer, *, expected_identity=None):
        owner, scope = self.identity()
        if expected_identity is not None and (owner, scope) != expected_identity:
            raise PermissionError("????? ??????? ??????????. ????????? ??????.")
        entry = {"id": uuid4().hex, "question": payload["question"].strip(), "answer": answer}
        with self.web.database.connect() as db, write_transaction(db):
            db.execute("INSERT INTO copilot_history (id, owner, scope, question, answer) VALUES (%s, %s, %s, %s, %s::jsonb)",
                       (entry["id"], owner, scope, entry["question"], json.dumps(answer, ensure_ascii=False, allow_nan=False, default=_encode)))
        return entry

    def list(self):
        owner, scope = self.identity()
        with self.web.database.connect() as db:
            rows = db.execute("SELECT id, question, answer FROM copilot_history WHERE owner=%s AND scope=%s ORDER BY created_at DESC, id DESC LIMIT 100", (owner, scope)).fetchall()
        return {"entries": rows}

    def clear(self):
        owner, scope = self.identity()
        with self.web.database.connect() as db, write_transaction(db):
            db.execute("DELETE FROM copilot_history WHERE owner=%s AND scope=%s", (owner, scope))
        return {"cleared": True}
