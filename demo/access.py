"""Local demo accounts, persisted sessions, and office-scoped permissions."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.database import Database, install_schema, write_transaction


PASSWORD_ITERATIONS = 600_000
SESSION_SECONDS = 8 * 60 * 60
DEMO_PASSWORD = "pei-demo-only"
DEMO_ROLES = ("employee", "office_manager", "operations", "regional_manager", "admin")
_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_READ = frozenset(("registry.read", "energy.read", "operations.read"))
_OPERATION_MANAGER = frozenset(("operations.create", "operations.assign", "operations.verify",
                                "operations.cancel", "operations.template", "automation.manage"))
_PERMISSIONS = {
    "employee": _READ | {"energy.import", "operations.work"},
    "office_manager": _READ | _OPERATION_MANAGER | {"energy.import", "energy.approve", "registry.update"},
    "operations": _READ | _OPERATION_MANAGER | {"operations.work"},
    "regional_manager": _READ | {"registry.create", "registry.update", "registry.archive"},
    "admin": _READ | {"operations.create", "registry.create", "registry.update", "registry.archive",
                      "registry.relocate", "registry.configure", "access.manage", "energy.ledger.write", "energy.import",
                      "automation.manage"},
}


class InvalidCredentials(PermissionError):
    """The supplied username and password do not authenticate an account."""


class AccountConflict(ValueError):
    """The requested username is already assigned."""


@dataclass(frozen=True)
class Actor:
    username: str
    role: str
    office_id: str | None = None
    region_id: str | None = None

    @property
    def permissions(self) -> frozenset[str]:
        return _PERMISSIONS.get(self.role, frozenset())

    def in_scope(self, office_id: str | None, region_id: str | None) -> bool:
        if self.role == "admin":
            return True
        if self.office_id is not None:
            return self.office_id == office_id
        return self.region_id is not None and self.region_id == region_id

    def can(self, action: str, *, office_id: str | None = None, region_id: str | None = None) -> bool:
        return action in self.permissions and self.in_scope(office_id, region_id)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS access_user (
    username TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    office_id TEXT,
    region_id TEXT,
    password_digest BYTEA NOT NULL,
    salt BYTEA NOT NULL,
    iterations INTEGER NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS access_session (
    token_digest BYTEA PRIMARY KEY,
    username TEXT NOT NULL REFERENCES access_user(username),
    expires_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS access_session_expiry ON access_session(expires_at);
"""


def _actor(username, role, office_id, region_id):
    if not isinstance(username, str) or not _USERNAME.fullmatch(username):
        raise ValueError("username must contain 1 to 64 lowercase letters, digits or ._-")
    if not isinstance(role, str) or role not in _PERMISSIONS:
        raise ValueError("unknown role")
    for name, value in (("office_id", office_id), ("region_id", region_id)):
        if value is not None and (not isinstance(value, str) or not value.strip() or value.strip() != value):
            raise ValueError(f"{name} must be a nonempty identifier")
    has_office = office_id is not None
    has_region = region_id is not None
    valid = {
        "employee": has_office and not has_region,
        "office_manager": has_office and not has_region,
        "operations": has_office != has_region,
        "regional_manager": has_region and not has_office,
        "admin": not (has_office or has_region),
    }
    if not valid[role]:
        raise ValueError("the supplied office or region scope is incompatible with the role")
    return Actor(username, role, office_id, region_id)


def _password_bytes(password):
    if not isinstance(password, str) or not 8 <= len(password) <= 1024:
        return None
    try:
        return password.encode("utf-8")
    except UnicodeEncodeError:
        return None


def _password_digest(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password, salt, iterations)


def _token_digest(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


class AuthStore:
    def __init__(self, database: Database, *, clock=None, session_seconds=SESSION_SECONDS, public=False):
        if type(session_seconds) is not int or session_seconds < 1:
            raise ValueError("session_seconds must be a positive integer")
        self.db = database.connect()
        try:
            install_schema(self.db, _SCHEMA)
        except BaseException:
            self.db.close()
            raise
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.session_seconds = session_seconds
        self.public = public
        self._dummy_salt = secrets.token_bytes(16)
        self._dummy_digest = secrets.token_bytes(32)

    def close(self):
        self.db.close()

    def office_responsibles(self, office_id, region_id):
        rows = self.db.execute(
            """SELECT username FROM access_user
               WHERE office_id = %s OR (office_id IS NULL AND region_id = %s)
               ORDER BY username""",
            (office_id, region_id),
        )
        return [row["username"] for row in rows]

    def _now(self):
        now = self.clock()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return now.timestamp()

    def _insert_user(self, actor, password, now):
        salt = secrets.token_bytes(16)
        digest = _password_digest(password, salt, PASSWORD_ITERATIONS)
        self.db.execute(
            """INSERT INTO access_user
               (username,role,office_id,region_id,password_digest,salt,iterations,created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (actor.username, actor.role, actor.office_id, actor.region_id,
             digest, salt, PASSWORD_ITERATIONS, now),
        )

    def create_user(self, username, password, role, *, office_id=None, region_id=None):
        """Create one account. The calling administration flow authorizes this action."""
        actor = _actor(username, role, office_id, region_id)
        password_bytes = _password_bytes(password)
        if password_bytes is None:
            raise ValueError("password must contain 8 to 1024 Unicode characters")
        if self.public and password == DEMO_PASSWORD:
            raise ValueError("Для внешнего стенда используйте индивидуальный пароль.")
        with write_transaction(self.db):
            existing = self.db.execute("SELECT 1 FROM access_user WHERE username=%s", (username,)).fetchone()
            if existing:
                raise AccountConflict("username is already assigned")
            self._insert_user(actor, password_bytes, self._now())
        return actor

    def initialize_public(self, password):
        """Bootstrap a private administrator once and reject demo schemas."""
        with write_transaction(self.db):
            rows = self.db.execute(
                "SELECT salt,password_digest,iterations FROM access_user WHERE username=ANY(%s)",
                (list(DEMO_ROLES),),
            ).fetchall()
            if any(hmac.compare_digest(
                _password_digest(DEMO_PASSWORD.encode(), row["salt"], row["iterations"]), row["password_digest"],
            ) for row in rows):
                raise ValueError("В схеме есть демо-учётные записи. Укажите отдельную схему для внешнего стенда.")
            if self.db.execute("SELECT 1 FROM access_user WHERE role='admin' LIMIT 1").fetchone():
                return
            if self.db.execute("SELECT 1 FROM access_user LIMIT 1").fetchone():
                raise ValueError("В схеме внешнего стенда отсутствует администратор.")
            encoded = _password_bytes(password)
            if encoded is None or len(password) < 16 or password == DEMO_PASSWORD:
                raise ValueError("Для пустой внешней схемы задайте PEI_BOOTSTRAP_ADMIN_PASSWORD длиной от 16 символов.")
            self._insert_user(_actor("admin", "admin", None, None), encoded, self._now())

    def seed_demo(self, office_id="DEMO-OPS-0012", region_id="R01"):
        """Explicitly create five synthetic accounts without changing existing users."""
        if self.public:
            raise ValueError("Демо-учётные записи недоступны на внешнем стенде.")
        actors = (
            _actor("employee", "employee", office_id, None),
            _actor("office_manager", "office_manager", office_id, None),
            _actor("operations", "operations", None, region_id),
            _actor("regional_manager", "regional_manager", None, region_id),
            _actor("admin", "admin", None, None),
        )
        added = 0
        with write_transaction(self.db):
            now = self._now()
            password = DEMO_PASSWORD.encode("utf-8")
            for actor in actors:
                if self.db.execute("SELECT 1 FROM access_user WHERE username=%s", (actor.username,)).fetchone():
                    continue
                self._insert_user(actor, password, now)
                added += 1
        return added

    def login(self, username, password) -> str:
        row = None
        if isinstance(username, str) and _USERNAME.fullmatch(username):
            row = self.db.execute("SELECT * FROM access_user WHERE username=%s", (username,)).fetchone()
        encoded = _password_bytes(password)
        salt = row["salt"] if row is not None else self._dummy_salt
        expected = row["password_digest"] if row is not None else self._dummy_digest
        iterations = row["iterations"] if row is not None else PASSWORD_ITERATIONS
        digest = _password_digest(encoded or b"", salt, iterations)
        if not hmac.compare_digest(digest, expected) or row is None or encoded is None or (self.public and password == DEMO_PASSWORD):
            raise InvalidCredentials("Invalid username or password.")

        token = secrets.token_urlsafe(32)
        with write_transaction(self.db):
            now = self._now()
            self.db.execute("DELETE FROM access_session WHERE expires_at<=%s", (now,))
            self.db.execute(
                "INSERT INTO access_session(token_digest,username,expires_at) VALUES (%s,%s,%s)",
                (_token_digest(token), row["username"], now + self.session_seconds),
            )
        return token

    def lookup(self, token) -> Actor | None:
        digest = _token_digest(token)
        if digest is None:
            return None
        row = self.db.execute(
            """SELECT u.username,u.role,u.office_id,u.region_id FROM access_session s
               JOIN access_user u ON u.username=s.username
               WHERE s.token_digest=%s AND s.expires_at>%s""",
            (digest, self._now()),
        ).fetchone()
        return Actor(**dict(row)) if row is not None else None

    def logout(self, token):
        digest = _token_digest(token)
        if digest is not None:
            self.db.execute("DELETE FROM access_session WHERE token_digest=%s", (digest,))
