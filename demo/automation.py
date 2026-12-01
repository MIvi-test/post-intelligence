"""Office-scoped, versioned rules for server-computed daily anomalies."""

import json
import re
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

from backend.database import install_schema, write_transaction
from demo.office_energy import RESOURCE_UNITS
from demo.operations import WorkConflict


_METRICS = {"relative_percent", "excess", "cost_rub", "days"}
_MAX_ACTIONS = 10
_SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_rule (
    id TEXT PRIMARY KEY, office_id TEXT NOT NULL, owner TEXT NOT NULL,
    version INTEGER NOT NULL, status TEXT NOT NULL CHECK (status IN ('draft','active','disabled'))
);
CREATE TABLE IF NOT EXISTS automation_revision (
    rule_id TEXT NOT NULL REFERENCES automation_rule(id), version INTEGER NOT NULL,
    spec JSONB NOT NULL, actor TEXT NOT NULL, recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (rule_id, version)
);
CREATE TABLE IF NOT EXISTS automation_execution (
    rule_id TEXT NOT NULL, version INTEGER NOT NULL, episode TEXT NOT NULL,
    episode_start DATE NOT NULL, episode_end DATE NOT NULL,
    incident_id TEXT NOT NULL REFERENCES energy_incident(id),
    PRIMARY KEY (rule_id, version, episode),
    FOREIGN KEY (rule_id, version) REFERENCES automation_revision(rule_id, version)
);
CREATE TABLE IF NOT EXISTS automation_journal (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, rule_id TEXT NOT NULL REFERENCES automation_rule(id),
    version INTEGER NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, detail JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS automation_rule_office ON automation_rule(office_id);
CREATE INDEX IF NOT EXISTS automation_journal_rule ON automation_journal(rule_id, id DESC);
"""
_SELECT = """
SELECT r.*, v.spec FROM automation_rule AS r JOIN automation_revision AS v
ON v.rule_id = r.id AND v.version = r.version
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)


def _spec(payload):
    name, resource, logic = (payload.get(key) for key in ("name", "resource", "logic"))
    cooldown, conditions = payload.get("cooldown_days", 0), payload.get("conditions")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError("Введите название правила длиной 1–100 символов.")
    if not isinstance(resource, str) or resource not in RESOURCE_UNITS or logic not in ("all", "any"):
        raise ValueError("Выберите ресурс и способ объединения условий.")
    if type(cooldown) is not int or not 0 <= cooldown <= 90:
        raise ValueError("Интервал между действиями должен быть от 0 до 90 дней.")
    if not isinstance(conditions, list) or not 1 <= len(conditions) <= len(_METRICS):
        raise ValueError("Добавьте от одного до четырёх условий.")
    parsed = {}
    for condition in conditions:
        if not isinstance(condition, dict):
            raise ValueError("Условие должно содержать показатель и порог.")
        metric, raw = condition.get("metric"), condition.get("minimum")
        if not isinstance(metric, str) or metric not in _METRICS or metric in parsed:
            raise ValueError("Выберите разные показатели из списка.")
        if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,9}(?:[.,][0-9]{1,6})?", raw):
            raise ValueError("Введите положительный или нулевой числовой порог.")
        value = Decimal(raw.replace(",", "."))
        if metric == "days" and (value != value.to_integral_value() or not 1 <= value <= 366):
            raise ValueError("Длительность задаётся целым числом от 1 до 366.")
        parsed[metric] = format(value.normalize(), "f")
    return {"name": name.strip(), "resource": resource, "logic": logic, "cooldown_days": cooldown,
            "conditions": [{"metric": metric, "minimum": value} for metric, value in parsed.items()]}


def _matches(spec, card):
    observed = card["observation"]
    excess, baseline = Decimal(observed["excess"]), Decimal(observed["baseline"])
    bounds = card["period"]
    metrics = {
        "relative_percent": 100 * excess / baseline if baseline > 0 else None,
        "excess": excess, "cost_rub": observed["residual_cost_rub"],
        "days": (bounds["end_exclusive"] - bounds["start"]).days,
    }
    checks = []
    for condition in spec["conditions"]:
        value = metrics[condition["metric"]]
        passed = value is not None and Decimal(value) >= Decimal(condition["minimum"])
        checks.append({**condition, "value": value, "passed": passed})
    matched = (all if spec["logic"] == "all" else any)(item["passed"] for item in checks)
    return checks, matched


class AutomationRules:
    def __init__(self, app):
        self.app = app
        self.db = app.operations.db
        install_schema(self.db, _SCHEMA)

    def _load(self, rule_id, *, writing=False):
        if not isinstance(rule_id, str) or not re.fullmatch(r"[a-f0-9]{32}", rule_id):
            raise LookupError("Правило не найдено.")
        rule = self.db.execute(_SELECT + " WHERE r.id=%s", (rule_id,)).fetchone()
        if rule is None:
            raise LookupError("Правило не найдено.")
        self.app._work_office(rule["office_id"], writing=writing, action="automation.manage")
        return rule

    def _journal(self, rule, event, detail):
        self.db.execute(
            """INSERT INTO automation_journal(rule_id,version,actor,event,detail) VALUES (%s,%s,%s,%s,%s::jsonb)""",
            (rule["id"], rule["version"], self.app._actor_name(), event, _json(detail)),
        )

    @staticmethod
    def _require_revision(rule, payload):
        if type(payload.get("expected_version")) is not int or rule["version"] != payload["expected_version"] \
                or rule["status"] != payload.get("expected_status"):
            raise WorkConflict("Правило изменилось. Загрузите актуальную версию.")

    def list(self, query):
        office_id = query["office_id"][0]
        self.app._work_office(office_id, action="automation.manage")
        rules = self.db.execute(_SELECT + " WHERE r.office_id=%s ORDER BY r.id", (office_id,)).fetchall()
        return {"rules": rules}

    def details(self, rule_id):
        rule = self._load(rule_id)
        journal = self.db.execute(
            """SELECT version, actor, event, detail, recorded_at FROM automation_journal
               WHERE rule_id=%s ORDER BY id DESC LIMIT 20""", (rule_id,),
        ).fetchall()
        revisions = self.db.execute(
            "SELECT version,spec,actor,recorded_at FROM automation_revision WHERE rule_id=%s ORDER BY version DESC",
            (rule_id,),
        ).fetchall()
        return {"rule": rule, "journal": journal, "revisions": revisions}

    def save(self, payload):
        spec = _spec(payload)
        office = self.app._work_office(payload["office_id"], writing=True, action="automation.manage")
        self.app._require_simulation_office(office["id"])
        rule_id = payload.get("id")
        with write_transaction(self.db):
            if rule_id:
                rule = self._load(rule_id, writing=True)
                if rule["office_id"] != office["id"]:
                    raise ValueError("Область существующего правила менять нельзя.")
                self._require_revision(rule, payload)
                if rule["status"] == "active":
                    raise ValueError("Отключите правило перед редактированием.")
                version = rule["version"] + 1
                self.db.execute("UPDATE automation_rule SET version=%s,status='draft' WHERE id=%s", (version, rule_id))
            else:
                rule_id, version = uuid4().hex, 1
                self.db.execute(
                    "INSERT INTO automation_rule VALUES (%s,%s,%s,%s,'draft')",
                    (rule_id, office["id"], self.app._actor_name(), version),
                )
            self.db.execute(
                "INSERT INTO automation_revision(rule_id,version,spec,actor) VALUES (%s,%s,%s::jsonb,%s)",
                (rule_id, version, _json(spec), self.app._actor_name()),
            )
            self._journal({"id": rule_id, "version": version}, "draft", {"name": spec["name"]})
        return self.details(rule_id)

    def set_status(self, payload):
        target = payload.get("status")
        if target not in ("active", "disabled"):
            raise ValueError("Правило можно активировать или отключить.")
        with write_transaction(self.db):
            rule = self._load(payload["id"], writing=True)
            self._require_revision(rule, payload)
            if target == "active":
                self.app._work_office(rule["office_id"], writing=True, action="operations.create")
            if target != rule["status"]:
                self.db.execute("UPDATE automation_rule SET status=%s WHERE id=%s", (target, rule["id"]))
                self._journal(rule, target, {})
        return self.details(rule["id"])

    def _plan(self, rule, payload):
        start, end = self.app._work_range(payload)
        result = self.app.daily_diagnosis({"office_id": rule["office_id"], "resource": rule["spec"]["resource"],
                                           "start": start.isoformat(), "end": end.isoformat()})
        entries = []
        for card in result["recommendations"]:
            if card["status"] == "potential":
                checks, eligible = _matches(rule["spec"], card)
                entries.append((card, {"episode": card["id"], **card["period"], "checks": checks, "matched": eligible}))
        plan = {"id": rule["id"], "version": rule["version"], "start": start, "end": end,
                "model_version": result["analysis"].get("model_version"), "data_status": result["analysis"]["status"],
                "episodes": [row for _, row in entries]}
        plan["token"] = sha256(_json(plan).encode()).hexdigest()
        plan["match_count"] = sum(row["matched"] for _, row in entries)
        return plan, entries

    def preview(self, payload):
        rule = self._load(payload["id"])
        self._require_revision(rule, payload)
        plan, entries = self._plan(rule, payload)
        for _, entry in entries:
            status, prior = self._prior_execution(rule, entry) if entry["matched"] else ("skipped", None)
            entry["planned_action"] = {"status": status, **({"incident_id": prior["incident_id"]} if prior else {})}
        return plan

    def execute(self, payload):
        rule = self._load(payload["id"], writing=True)
        self._require_revision(rule, payload)
        self.app._work_office(rule["office_id"], writing=True, action="operations.create")
        if rule["status"] != "active":
            raise ValueError("Сначала активируйте правило.")
        plan, entries = self._plan(rule, payload)
        if plan["token"] != payload.get("token"):
            raise WorkConflict("Входы изменились. Выполните пробный запуск ещё раз.")
        if plan["match_count"] > _MAX_ACTIONS:
            raise ValueError("Разбейте период на части. За один запуск можно обработать до 10 эпизодов.")
        with write_transaction(self.db):
            current = self._load(rule["id"], writing=True)
            self._require_revision(current, payload)
            outcomes = [self._apply(current, card, entry) for card, entry in entries if entry["matched"]]
            self._journal(current, "executed", {"start": plan["start"], "end": plan["end"],
                                                "data_status": plan["data_status"], "outcomes": outcomes,
                                                "filtered": len(entries) - len(outcomes)})
        return {"outcomes": outcomes, "match_count": plan["match_count"]}

    def _prior_execution(self, rule, entry):
        start, end = entry["start"], entry["end_exclusive"]
        cooldown = timedelta(days=rule["spec"]["cooldown_days"])
        key = (rule["id"], rule["version"])
        earlier = self.db.execute(
            """SELECT episode,episode_start,episode_end,incident_id FROM automation_execution
               WHERE rule_id=%s AND version=%s AND (episode=%s OR (episode_start < %s AND episode_end > %s))
               ORDER BY (episode=%s) DESC, (episode_start < %s AND episode_end > %s) DESC, episode_start LIMIT 1""",
            (*key, entry["episode"], end + cooldown, start - cooldown, entry["episode"], end, start),
        ).fetchone()
        if earlier is None:
            return "candidate", None
        overlaps = earlier["episode_start"] < end and earlier["episode_end"] > start
        return ("duplicate" if earlier["episode"] == entry["episode"] or overlaps else "cooldown"), earlier

    def _apply(self, rule, card, entry):
        start, end = entry["start"], entry["end_exclusive"]
        key = rule["id"], rule["version"]
        status, earlier = self._prior_execution(rule, entry)
        if earlier:
            if status == "duplicate":
                self.db.execute(
                    """UPDATE automation_execution SET episode_start=LEAST(episode_start,%s),
                       episode_end=GREATEST(episode_end,%s) WHERE rule_id=%s AND version=%s AND episode=%s""",
                    (start, end, *key, earlier["episode"]),
                )
            return {"episode": entry["episode"], "status": status, "incident_id": earlier["incident_id"]}
        incident = self.app.incidents.record_recommendation(card)
        self.db.execute("INSERT INTO automation_execution VALUES (%s,%s,%s,%s,%s,%s)",
                        (*key, entry["episode"], start, end, incident["id"]))
        return {"episode": entry["episode"], "status": "applied", "incident_id": incident["id"]}
