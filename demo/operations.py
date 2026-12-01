"""Local work calendar with audited transitions and recurring templates."""

import json
from calendar import monthrange
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.database import Database, install_schema, write_transaction


SCHEDULED = frozenset(("planned", "assigned", "accepted", "in_progress", "rejected"))
TRANSITIONS = {
    "planned": {"assigned", "cancelled"},
    "assigned": {"accepted", "rejected", "cancelled"},
    "accepted": {"in_progress", "rejected", "cancelled"},
    "in_progress": {"completed", "rejected", "cancelled"},
    "completed": {"verified", "rejected"},
    "rejected": {"assigned", "cancelled"},
    "verified": set(),
    "cancelled": set(),
}
WORK_TYPES = frozenset(("cleaning", "maintenance", "verification", "repair", "inspection",
                        "diagnosis", "modernization"))


class WorkNotFound(LookupError):
    """The task or template identifier is unknown."""


class WorkConflict(ValueError):
    """A submitted work or template version no longer matches."""


def _text(value, field, *, optional=False):
    if optional and (value is None or value == ""):
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    return value.strip()


def _date(value, field):
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            pass
    if type(value) is not date:
        raise ValueError(f"{field} must be a calendar date")
    return value


def _timestamp(value, field):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            pass
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must be an ISO timestamp with a time zone offset")
    return value


def _utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _zone(value):
    name = _text(value, "timezone")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ValueError("unknown timezone") from error


def _version(value, current):
    if type(value) is not int or value < 1:
        raise ValueError("expected_version must be a positive integer")
    if value != current:
        raise WorkConflict("The stored version changed. Reload the record and try again.")


def _work_fields(payload, allowed_types=WORK_TYPES):
    if not isinstance(payload, Mapping):
        raise ValueError("work data must be an object")
    kind = _text(payload.get("work_type"), "work_type")
    if kind not in allowed_types:
        raise ValueError("unknown work_type")
    return {
        "office_id": _text(payload.get("office_id"), "office_id"),
        "work_type": kind,
        "title": _text(payload.get("title"), "title"),
        "description": _text(payload.get("description"), "description", optional=True),
        "asset_id": _text(payload.get("asset_id"), "asset_id", optional=True),
        "assignee": _text(payload.get("assignee"), "assignee", optional=True),
    }


def _template_fields(payload, allowed_types=WORK_TYPES):
    result = _work_fields(payload, allowed_types)
    starts_on = _date(payload.get("starts_on"), "starts_on")
    zone = _zone(payload.get("timezone"))
    frequency = payload.get("frequency")
    if frequency not in ("weekly", "monthly"):
        raise ValueError("frequency must be weekly or monthly")
    raw_time = payload.get("time_of_day")
    try:
        wall_time = time.fromisoformat(raw_time)
    except (TypeError, ValueError) as error:
        raise ValueError("time_of_day must be a wall clock time") from error
    if wall_time.tzinfo is not None:
        raise ValueError("time_of_day must not include an offset")
    duration = payload.get("duration_minutes")
    if type(duration) is not int or duration < 1:
        raise ValueError("duration_minutes must be a positive integer")
    active = payload.get("active", True)
    if type(active) is not bool:
        raise ValueError("active must be a boolean")
    return {
        **result, "starts_on": starts_on.isoformat(), "timezone": zone.key, "frequency": frequency,
        "time_of_day": wall_time.isoformat(), "duration_minutes": duration, "active": active,
    }


def _next_month(day):
    if day.year == 9999 and day.month == 12:
        return date.max
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _occurrences(settings, start, end):
    anchor = date.fromisoformat(settings["starts_on"])
    start = max(start, anchor)
    if start >= end:
        return
    if settings["frequency"] == "weekly":
        delta = (anchor.weekday() - start.weekday()) % 7
        if delta < (end - start).days:
            occurrence = start + timedelta(days=delta)
            while occurrence < end:
                period_start = occurrence - timedelta(days=occurrence.weekday())
                yield f"week:{period_start}", occurrence
                if (end - occurrence).days <= 7:
                    break
                occurrence += timedelta(days=7)
    else:
        month = start.replace(day=1)
        while month < end:
            day = month.replace(day=min(anchor.day, monthrange(month.year, month.month)[1]))
            following = _next_month(month)
            if start <= day < end:
                yield f"month:{month:%Y-%m}", day
            month = following


_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations_template (
    id TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS operations_template_revision (
    template_id TEXT NOT NULL REFERENCES operations_template(id),
    version INTEGER NOT NULL,
    effective_on TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    settings TEXT NOT NULL,
    PRIMARY KEY(template_id, version)
);
CREATE TABLE IF NOT EXISTS operations_work (
    id TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    work_type TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    asset_id TEXT,
    assignee TEXT,
    planned_at TEXT NOT NULL,
    planned_day TEXT NOT NULL,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL,
    version INTEGER NOT NULL,
    template_id TEXT REFERENCES operations_template(id),
    template_version INTEGER,
    period_key TEXT,
    UNIQUE(template_id, period_key),
    UNIQUE(template_id, planned_day)
);
CREATE INDEX IF NOT EXISTS operations_work_calendar ON operations_work(office_id, planned_day, due_at);
CREATE INDEX IF NOT EXISTS operations_work_deadlines ON operations_work(office_id, due_at);
CREATE TABLE IF NOT EXISTS operations_work_request (
    actor TEXT NOT NULL,
    request_id TEXT NOT NULL,
    work_id TEXT NOT NULL REFERENCES operations_work(id),
    inputs JSONB NOT NULL,
    PRIMARY KEY (actor, request_id)
);
CREATE TABLE IF NOT EXISTS operations_notification (
    id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL REFERENCES operations_work(id),
    kind TEXT NOT NULL CHECK (kind IN ('reminder', 'escalation')),
    due_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(work_id, kind, due_at)
);
CREATE TABLE IF NOT EXISTS operations_notification_read (
    notification_id TEXT NOT NULL REFERENCES operations_notification(id),
    username TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY(notification_id, username)
);
CREATE TABLE IF NOT EXISTS operations_event (
    work_id TEXT NOT NULL REFERENCES operations_work(id),
    version INTEGER NOT NULL,
    previous_status TEXT,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    assignee TEXT,
    note TEXT,
    PRIMARY KEY(work_id, version)
);
CREATE TABLE IF NOT EXISTS operations_completion (
    work_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    checklist JSONB NOT NULL,
    photo BYTEA NOT NULL,
    PRIMARY KEY(work_id, version),
    FOREIGN KEY(work_id, version) REFERENCES operations_event(work_id, version)
);
"""


class OperationsStore:
    """Persist work and templates. The caller checks authority and office access."""

    def __init__(self, database: Database, *, clock=None, configured_work_types=None):
        self.db = database.connect()
        try:
            install_schema(self.db, _SCHEMA)
        except BaseException:
            self.db.close()
            raise
        self.configured_work_types = configured_work_types or dict
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def close(self):
        self.db.close()

    def _allowed_work_types(self):
        return WORK_TYPES.union(self.configured_work_types())

    def _now(self):
        return _timestamp(self.clock(), "clock")

    def _work_row(self, work_id):
        row = self.db.execute("SELECT * FROM operations_work WHERE id = %s", (work_id,)).fetchone()
        if row is None:
            raise WorkNotFound(f"Unknown work: {work_id}")
        return dict(row)

    def _event(self, work, actor, now, *, previous=None, note=None):
        self.db.execute(
            """INSERT INTO operations_event
               (work_id,version,previous_status,status,actor,recorded_at,assignee,note)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (work["id"], work["version"], previous, work["status"], actor, _utc(now), work["assignee"], note),
        )

    def _insert_work(self, fields, planned, due, actor, now, *, planned_day=None,
                     template_id=None, template_version=None, period_key=None):
        row = {
            "id": uuid4().hex, **fields, "planned_at": _utc(planned),
            "planned_day": (planned_day or planned.date()).isoformat(), "due_at": _utc(due),
            "status": "planned", "version": 1, "template_id": template_id,
            "template_version": template_version, "period_key": period_key,
        }
        self.db.execute(
            """INSERT INTO operations_work
               (id,office_id,work_type,title,description,asset_id,assignee,planned_at,planned_day,due_at,
                status,version,template_id,template_version,period_key)
               VALUES (%(id)s, %(office_id)s, %(work_type)s, %(title)s, %(description)s, %(asset_id)s,
                       %(assignee)s, %(planned_at)s, %(planned_day)s, %(due_at)s, %(status)s, %(version)s,
                       %(template_id)s, %(template_version)s, %(period_key)s)""",
            row,
        )
        self._event(row, actor, now)
        return row

    def create_work(self, payload, actor):
        actor = _text(actor, "actor")
        fields = _work_fields(payload, self._allowed_work_types())
        planned = _timestamp(payload.get("planned_at"), "planned_at")
        due = _timestamp(payload.get("due_at"), "due_at")
        if _utc(due) < _utc(planned):
            raise ValueError("due_at must not be before planned_at")
        request_id = payload.get("request_id")
        if request_id is not None:
            if not isinstance(request_id, str):
                raise ValueError("Идентификатор запроса должен быть UUID.")
            try:
                request_id = UUID(request_id).hex
            except ValueError:
                raise ValueError("Идентификатор запроса должен быть UUID.") from None
        with write_transaction(self.db):
            now = self._now()
            if request_id is None:
                return self._with_due(self._insert_work(fields, planned, due, actor, now), now)
            inputs = {**fields, "planned_at": _utc(planned), "planned_day": planned.date().isoformat(), "due_at": _utc(due)}
            previous = self.db.execute(
                "SELECT work_id, inputs FROM operations_work_request WHERE actor = %s AND request_id = %s",
                (actor, request_id),
            ).fetchone()
            if previous:
                if previous["inputs"] != inputs:
                    raise WorkConflict("Этот запрос уже создал работу с другими параметрами.")
                return self.get_work(previous["work_id"], as_of=now)
            created = self._insert_work(fields, planned, due, actor, now)
            self.db.execute(
                "INSERT INTO operations_work_request VALUES (%s, %s, %s, %s::jsonb)",
                (actor, request_id, created["id"], json.dumps(inputs, ensure_ascii=False)),
            )
            return self._with_due(created, now)

    @staticmethod
    def _with_due(row, as_of):
        seconds = (datetime.fromisoformat(row["due_at"]) - as_of.astimezone(timezone.utc)).total_seconds()
        scheduled = row["status"] in SCHEDULED
        return {**row, "overdue": scheduled and seconds < 0, "due_soon": scheduled and 0 <= seconds <= 86400}

    def get_work(self, work_id, *, as_of=None):
        now = self._now() if as_of is None else _timestamp(as_of, "as_of")
        return self._with_due(self._work_row(work_id), now)

    def count_overdue(self, office_ids):
        return self.db.execute(
            "SELECT count(*) AS total FROM operations_work WHERE office_id = ANY(%s) AND status = ANY(%s) AND due_at < %s",
            (list(office_ids), sorted(SCHEDULED), _utc(self._now())),
        ).fetchone()["total"]

    def list_work(self, *, office_id=None, office_ids=None, status=None, start=None, end=None, as_of=None):
        now = self._now() if as_of is None else _timestamp(as_of, "as_of")
        left = _date(start, "start") if start is not None else None
        right = _date(end, "end") if end is not None else None
        if left is not None and right is not None and left >= right:
            raise ValueError("end must be later than start")
        if status is not None and status not in TRANSITIONS:
            raise ValueError("unknown status")
        query = "SELECT * FROM operations_work WHERE 1=1"
        params = []
        if office_ids is not None:
            query += " AND office_id = ANY(%s)"
            params.append(list(office_ids))
        for condition, value in (
            ("office_id = %s", office_id), ("status = %s", status),
            ("planned_day >= %s", left.isoformat() if left is not None else None),
            ("planned_day < %s", right.isoformat() if right is not None else None),
        ):
            if value is not None:
                query += " AND " + condition
                params.append(value)
        query += " ORDER BY planned_at,id"
        return [self._with_due(dict(row), now) for row in self.db.execute(query, params)]

    def notifications(self, office_id, username, *, can_assign=False, demo=False, read_id=None):
        """Materialize the current deadline alerts and return the actor's unread inbox."""
        now = self._now()
        when = _utc(now)
        with write_transaction(self.db):
            self.db.execute(
                """INSERT INTO operations_notification (id, work_id, kind, due_at, created_at)
                   SELECT gen_random_uuid()::text, id, CASE WHEN due_at < %s THEN 'escalation' ELSE 'reminder' END,
                          due_at, %s
                   FROM operations_work WHERE office_id = %s AND status = ANY(%s) AND due_at <= %s
                   ON CONFLICT (work_id, kind, due_at) DO NOTHING""",
                (when, when, office_id, sorted(SCHEDULED), _utc(now + timedelta(days=1))),
            )
            rows = self.db.execute(
                """SELECT n.id, n.kind, n.created_at, w.id AS work_id, w.title, w.planned_day, w.due_at, w.assignee
                   FROM operations_notification n JOIN operations_work w
                     ON w.id = n.work_id AND w.due_at = n.due_at
                   LEFT JOIN operations_notification_read r ON r.notification_id = n.id AND r.username = %(user)s
                   WHERE w.office_id = %(office)s AND w.status = ANY(%(active)s)
                     AND ((n.kind = 'escalation' AND w.due_at < %(now)s AND %(manager)s)
                       OR (n.kind = 'reminder' AND w.due_at >= %(now)s AND w.due_at <= %(until)s
                           AND (%(demo)s OR w.assignee = %(user)s OR (w.assignee IS NULL AND %(manager)s))))
                     AND CASE WHEN %(read_id)s::text IS NULL THEN r.notification_id IS NULL ELSE n.id = %(read_id)s END
                   ORDER BY (n.kind = 'escalation') DESC, w.due_at, n.id LIMIT 50""",
                {"office": office_id, "active": sorted(SCHEDULED), "now": when,
                 "until": _utc(now + timedelta(days=1)), "user": username,
                 "manager": can_assign, "demo": demo, "read_id": read_id},
            ).fetchall()
            if read_id is None:
                return rows
            if not rows:
                raise WorkNotFound("Уведомление недоступно.")
            self.db.execute(
                """INSERT INTO operations_notification_read (notification_id, username, read_at)
                   VALUES (%s, %s, %s) ON CONFLICT DO NOTHING""",
                (read_id, username, when),
            )

    def transition(self, work_id, status, expected_version, actor, *, assignee=None, note=None):
        actor = _text(actor, "actor")
        assignee = _text(assignee, "assignee", optional=True)
        note = _text(note, "note", optional=True)
        with write_transaction(self.db):
            work = self._work_row(work_id)
            _version(expected_version, work["version"])
            if status not in TRANSITIONS[work["status"]]:
                raise ValueError(f"invalid transition from {work['status']} to {status}")
            if status == "assigned":
                assignee = _text(assignee or work["assignee"], "assignee")
            elif assignee is not None:
                raise ValueError("assignee can be changed only when assigning a task")
            else:
                assignee = work["assignee"]
            now = self._now()
            new = {**work, "status": status, "assignee": assignee, "version": work["version"] + 1}
            self.db.execute(
                "UPDATE operations_work SET status=%s,assignee=%s,version=%s WHERE id=%s",
                (status, assignee, new["version"], work_id),
            )
            self._event(new, actor, now, previous=work["status"], note=note)
            return self._with_due(new, now)

    def complete_with_report(self, work_id, expected_version, actor, *, checklist, note, photo):
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError("Укажите положительную версию работы.")
        version = expected_version + 1
        with write_transaction(self.db):
            previous = self.db.execute(
                """SELECT c.checklist, c.photo, e.note, e.actor
                   FROM operations_completion c JOIN operations_event e USING (work_id, version)
                   WHERE c.work_id=%s AND c.version=%s""",
                (work_id, version),
            ).fetchone()
            if previous is not None:
                if previous != {"checklist": checklist, "photo": photo, "note": note, "actor": actor}:
                    raise WorkConflict("Для этой версии уже отправлен другой отчёт.")
                return
            self.transition(work_id, "completed", expected_version, actor, note=note)
            self.db.execute(
                "INSERT INTO operations_completion VALUES (%s,%s,%s::jsonb,%s)",
                (work_id, version, json.dumps(checklist, ensure_ascii=False), photo),
            )

    def completion_reports(self, work_id):
        return {row["version"]: row["checklist"] for row in self.db.execute(
            "SELECT version, checklist FROM operations_completion WHERE work_id=%s", (work_id,),
        )}

    def completion_photo(self, work_id, version):
        row = self.db.execute(
            "SELECT photo FROM operations_completion WHERE work_id=%s AND version=%s", (work_id, version),
        ).fetchone()
        if row is None:
            raise WorkNotFound("Фото выполнения не найдено.")
        return row["photo"]

    def history(self, work_id):
        self._work_row(work_id)
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM operations_event WHERE work_id=%s ORDER BY version", (work_id,),
        )]

    def _template(self, template_id):
        row = self.db.execute(
            """SELECT t.id AS id,r.version,r.effective_on,r.actor,r.recorded_at,r.settings
               FROM operations_template t JOIN operations_template_revision r
               ON r.template_id=t.id AND r.version=t.version WHERE t.id=%s""",
            (template_id,),
        ).fetchone()
        if row is None:
            raise WorkNotFound(f"Unknown template: {template_id}")
        return self._unpack_revision(row)

    @staticmethod
    def _unpack_revision(row):
        revision = dict(row)
        settings = json.loads(revision.pop("settings"))
        return {**revision, **settings}

    def get_template(self, template_id):
        return self._template(template_id)

    def list_templates(self, *, office_id=None, include_inactive=False):
        query = "SELECT id FROM operations_template"
        params = ()
        if office_id is not None:
            query += " WHERE office_id=%s"
            params = (office_id,)
        rows = self.db.execute(query + " ORDER BY id", params).fetchall()
        templates = [self._template(row["id"]) for row in rows]
        return [item for item in templates if include_inactive or item["active"]]

    def _add_template_revision(self, template_id, version, settings, effective, actor, now):
        self.db.execute(
            """INSERT INTO operations_template_revision
               (template_id,version,effective_on,actor,recorded_at,settings) VALUES (%s,%s,%s,%s,%s,%s)""",
            (template_id, version, effective.isoformat(), actor, _utc(now), json.dumps(settings, ensure_ascii=False)),
        )

    def create_template(self, payload, actor):
        actor = _text(actor, "actor")
        settings = _template_fields(payload, self._allowed_work_types())
        template_id = uuid4().hex
        with write_transaction(self.db):
            self.db.execute(
                "INSERT INTO operations_template (id,office_id,version) VALUES (%s,%s,1)",
                (template_id, settings["office_id"]),
            )
            self._add_template_revision(
                template_id, 1, settings, _date(settings["starts_on"], "starts_on"), actor, self._now(),
            )
            return self._template(template_id)

    def update_template(self, template_id, payload, expected_version, actor):
        actor = _text(actor, "actor")
        if not isinstance(payload, Mapping):
            raise ValueError("template changes must be an object")
        work_types = self._allowed_work_types()
        with write_transaction(self.db):
            old = self._template(template_id)
            _version(expected_version, old["version"])
            previous_settings = _template_fields(old, work_types)
            allowed = set(previous_settings) | {"effective_on"}
            if set(payload) - allowed:
                raise ValueError("unknown template fields")
            settings = _template_fields({**old, **payload}, work_types)
            if settings["office_id"] != old["office_id"]:
                raise ValueError("create another template to change its office")
            if settings == previous_settings:
                return old
            now = self._now()
            today = now.astimezone(ZoneInfo(settings["timezone"])).date()
            previous = _date(old["effective_on"], "effective_on")
            supplied = payload.get("effective_on")
            effective = max(today, previous) if supplied is None else _date(supplied, "effective_on")
            if effective < max(today, previous):
                raise ValueError("template revisions cannot take effect before today or an existing revision")
            version = old["version"] + 1
            self._add_template_revision(template_id, version, settings, effective, actor, now)
            self.db.execute("UPDATE operations_template SET version=%s WHERE id=%s", (version, template_id))
            return self._template(template_id)

    def template_history(self, template_id):
        self._template(template_id)
        return [self._unpack_revision(row) for row in self.db.execute(
            """SELECT template_id AS id,version,effective_on,actor,recorded_at,settings
               FROM operations_template_revision WHERE template_id=%s ORDER BY version""",
            (template_id,),
        )]

    def _generation_plan(self, start, end, office_id, work_types):
        start, end = _date(start, "start"), _date(end, "end")
        if start >= end:
            raise ValueError("end must be later than start")
        plan = []
        for template in self.list_templates(office_id=office_id, include_inactive=True):
            revisions = self.template_history(template["id"])
            seen = set()
            for index, settings in enumerate(revisions):
                effective = _date(settings["effective_on"], "effective_on")
                cutoff = end
                if index + 1 < len(revisions):
                    cutoff = min(end, _date(revisions[index + 1]["effective_on"], "effective_on"))
                if not settings["active"] or effective >= cutoff:
                    continue
                zone = ZoneInfo(settings["timezone"])
                wall_time = time.fromisoformat(settings["time_of_day"])
                for key, day in _occurrences(settings, max(start, effective), cutoff):
                    if key in seen or day in seen:
                        continue
                    existing = self.db.execute(
                        """SELECT 1 FROM operations_work WHERE template_id=%s
                           AND (period_key=%s OR planned_day=%s) LIMIT 1""",
                        (settings["id"], key, day.isoformat()),
                    ).fetchone()
                    if existing:
                        continue
                    seen.update((key, day))
                    planned = datetime.combine(day, wall_time, zone).astimezone(timezone.utc)
                    due = planned + timedelta(minutes=settings["duration_minutes"])
                    plan.append({**_work_fields(settings, work_types), "planned_at": planned.isoformat(), "due_at": due.isoformat(),
                                 "planned_day": day.isoformat(), "template_id": settings["id"],
                                 "template_version": settings["version"], "period_key": key})
        return sorted(plan, key=lambda row: (row["planned_at"], row["template_id"]))

    @staticmethod
    def _generation_token(plan, start, end, office_id):
        return sha256(json.dumps([str(start), str(end), office_id, plan], sort_keys=True).encode()).hexdigest()

    def preview_generation(self, start, end, *, office_id):
        work_types = self._allowed_work_types()
        with write_transaction(self.db):
            plan = self._generation_plan(start, end, office_id, work_types)
        return {"works": plan, "count": len(plan), "token": self._generation_token(plan, start, end, office_id)}

    def generate(self, start, end, actor, *, office_id=None, token=None):
        """Create work for local dates in [start, end). Repeat calls create no duplicates."""
        actor = _text(actor, "actor")
        work_types = self._allowed_work_types()
        with write_transaction(self.db):
            plan = self._generation_plan(start, end, office_id, work_types)
            if plan and token is not None and token != self._generation_token(plan, start, end, office_id):
                raise WorkConflict("Расписание изменилось. Проверьте список работ повторно.")
            now = self._now()
            created = [self._with_due(self._insert_work(
                _work_fields(row, work_types), datetime.fromisoformat(row["planned_at"]), datetime.fromisoformat(row["due_at"]),
                actor, now, planned_day=date.fromisoformat(row["planned_day"]), template_id=row["template_id"],
                template_version=row["template_version"], period_key=row["period_key"],
            ), now) for row in plan]
        return sorted(created, key=lambda item: (item["planned_at"], item["id"]))
