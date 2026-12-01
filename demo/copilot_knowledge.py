"""Read-only retrieval of the bundled PEI methodology."""

import hashlib
import logging
import os
from http.client import HTTPException
from pathlib import Path
import re
from urllib.parse import urlsplit

from psycopg import sql

from backend.database import DatabaseError, install_schema, write_transaction
from demo.copilot_model import CopilotModel


_LOG = logging.getLogger(__name__)
_WORDS = re.compile(r"[а-яё]{3,}", re.IGNORECASE)
_ROOT = Path(__file__).resolve().parents[1] / "docs"
_DOCS = {
    "analytics": ("03_ENERGY_ANALYTICS.md", "Энергетическая аналитика"),
    "map": ("04_INFRASTRUCTURE_MAP.md", "Карта инфраструктуры"),
    "crisis": ("05_CRISIS_NAVIGATOR.md", "Кризисный навигатор"),
    "simulation": ("06_SIMULATION_MATH.md", "Математические симуляции"),
    "portfolio": ("07_SAVINGS_PORTFOLIO.md", "Портфель экономии"),
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS copilot_knowledge_passage (
    document text NOT NULL,
    section integer NOT NULL,
    title text NOT NULL,
    content text NOT NULL,
    digest text NOT NULL,
    search tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('russian', title), 'A') ||
        to_tsvector('russian', content)
    ) STORED,
    PRIMARY KEY (document, section)
);
CREATE INDEX IF NOT EXISTS copilot_knowledge_passage_search ON copilot_knowledge_passage USING GIN (search);
"""


class CopilotKnowledge:
    def __init__(self, web):
        self.web = web
        self.embedding = None
        self.vector_schema = None
        self.vocabulary = set()
        with web.database.connect() as db:
            install_schema(db, _SCHEMA)
            with write_transaction(db):
                for key, (filename, name) in _DOCS.items():
                    path = _ROOT / filename
                    if not path.is_file():
                        continue
                    body = path.read_text(encoding="utf-8-sig")
                    digest = hashlib.sha256(body.encode()).hexdigest()
                    self.vocabulary.update(_WORDS.findall(body.casefold()))
                    passages = [part.strip() for part in re.split(r"(?m)(?=^#{1,4} )", body) if part.strip()]
                    current = db.execute(
                        "SELECT digest FROM copilot_knowledge_passage WHERE document = %s AND section = 1",
                        (key,),
                    ).fetchone()
                    if current and current["digest"] == digest:
                        continue
                    db.execute("DELETE FROM copilot_knowledge_passage WHERE document = %s", (key,))
                    with db.cursor() as cursor:
                        cursor.executemany(
                            """INSERT INTO copilot_knowledge_passage(document, section, title, content, digest)
                               VALUES (%s, %s, %s, %s, %s)""",
                            [(key, number, name, passage, digest)
                             for number, passage in enumerate(passages, 1)],
                        )

    def index_vectors(self):
        model = os.getenv("PEI_COPILOT_EMBEDDING_MODEL", "").strip()
        if not model:
            return
        endpoint = os.getenv("PEI_COPILOT_EMBEDDING_URL", "http://ollama:11434")
        try:
            if urlsplit(endpoint).hostname not in {"ollama", "localhost", "127.0.0.1", "::1", "host.docker.internal"}:
                raise ValueError("Локальная модель эмбеддингов требует локальный адрес.")
            embedding = CopilotModel(endpoint, model, "ollama")
            with self.web.database.connect() as db:
                schema = db.execute(
                    """SELECT n.nspname AS name FROM pg_extension e JOIN pg_namespace n
                       ON n.oid = e.extnamespace WHERE e.extname = 'vector'""",
                ).fetchone()
                if not schema:
                    _LOG.warning("copilot_knowledge vector_unavailable=extension_missing")
                    return
                namespace = sql.Identifier(schema["name"])
                with write_transaction(db):
                    db.execute(sql.SQL("""
                        CREATE TABLE IF NOT EXISTS copilot_knowledge_vector (
                            document text NOT NULL, section integer NOT NULL, model text NOT NULL,
                            digest text NOT NULL, embedding {}.vector NOT NULL,
                            PRIMARY KEY (document, section, model),
                            FOREIGN KEY (document, section) REFERENCES copilot_knowledge_passage ON DELETE CASCADE
                        )
                    """).format(namespace))
                stale = db.execute(
                    """SELECT p.document, p.section, p.digest, p.content FROM copilot_knowledge_passage p
                       LEFT JOIN copilot_knowledge_vector v
                         ON (p.document,p.section,%s) = (v.document,v.section,v.model)
                       WHERE v.digest IS DISTINCT FROM p.digest ORDER BY p.document,p.section""", (model,),
                ).fetchall()
                for row in stale:
                    vector, = embedding.embed([row["content"][:6000]], timeout=20)
                    with write_transaction(db):
                        db.execute(sql.SQL("""
                            INSERT INTO copilot_knowledge_vector VALUES (%s, %s, %s, %s, %s::{}.vector)
                            ON CONFLICT (document, section, model)
                            DO UPDATE SET digest = excluded.digest, embedding = excluded.embedding
                        """).format(namespace), (row["document"], row["section"], model, row["digest"], vector))
            self.vector_schema = namespace
            self.embedding = embedding
        except (DatabaseError, OSError, HTTPException, TypeError, ValueError):
            _LOG.warning("copilot_knowledge vector_unavailable=indexing_failed")

    def approved_keywords(self, question):
        return sorted(set(_WORDS.findall(question.casefold())) & self.vocabulary)[:20]

    def semantic(self, question, document):
        # Only words already present in the bundled reference may reach the embedding model.
        approved = self.approved_keywords(question)
        embedding = self.embedding
        if not approved or embedding is None:
            return []
        try:
            vector, = embedding.embed([" ".join(approved)], timeout=4)
            namespace = self.vector_schema
            with self.web.database.connect() as db:
                return db.execute(sql.SQL("""
                    SELECT p.document, p.section, p.title, p.digest, left(p.content, 380) AS excerpt
                    FROM copilot_knowledge_passage p JOIN copilot_knowledge_vector v
                      ON (p.document, p.section, p.digest) = (v.document, v.section, v.digest)
                    WHERE v.model = %s AND (%s::text IS NULL OR p.document = %s)
                      AND {}.vector_dims(v.embedding) = {}.vector_dims(%s::{}.vector)
                    ORDER BY v.embedding OPERATOR({}.<=>) %s::{}.vector, p.document, p.section
                    LIMIT 4
                """).format(namespace, namespace, namespace, namespace, namespace),
                    (embedding.model, document, document, vector, vector)).fetchall()
        except (DatabaseError, OSError, HTTPException, TypeError, ValueError):
            _LOG.warning("copilot_knowledge vector_unavailable=query_failed")
            return []

    def search(self, question, *, document=None):
        self.web._require("energy.read")
        if document is not None and document not in _DOCS:
            raise ValueError("Раздел документации отсутствует.")
        keywords = re.sub(r"\b(?:как|что|где|покажи|документаци\w*|методик\w*|правил\w*|описани\w*|объясни)\b",
                          " ", question, flags=re.IGNORECASE).strip()
        if not keywords:
            return []
        with self.web.database.connect() as db:
            lexical = db.execute(
                """WITH query AS (SELECT websearch_to_tsquery('russian', %s) AS terms)
                   SELECT document, section, title, digest,
                          ts_headline('russian', content, terms, 'StartSel="", StopSel="", MaxWords=52, MinWords=18') AS excerpt
                   FROM copilot_knowledge_passage CROSS JOIN query
                   WHERE search @@ terms AND (%s::text IS NULL OR document = %s)
                   ORDER BY ts_rank_cd(search, terms) DESC, document, section
                   LIMIT 4""",
                (keywords, document, document),
            ).fetchall()
        ranks = {}
        entries = {}
        for results in (lexical, self.semantic(keywords, document)):
            for position, row in enumerate(results, 1):
                key = row["document"], row["section"]
                ranks[key] = ranks.get(key, 0) + 1 / (60 + position)
                entries.setdefault(key, row)
        return [entries[key] for key in sorted(ranks, key=ranks.get, reverse=True)[:4]]

    def passage(self, document, section):
        self.web._require("energy.read")
        if document not in _DOCS:
            raise LookupError("Источник отсутствует.")
        with self.web.database.connect() as db:
            row = db.execute(
                "SELECT title, content FROM copilot_knowledge_passage WHERE document = %s AND section = %s",
                (document, section),
            ).fetchone()
        if not row:
            raise LookupError("Источник отсутствует.")
        return f"{row['title']}\n\n{row['content']}"
