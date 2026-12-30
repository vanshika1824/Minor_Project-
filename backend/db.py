import os
from contextlib import contextmanager
from pathlib import Path
import mysql.connector
from mysql.connector import pooling


def load_env_file(env_path=None):
    """Lightweight .env loader (no external dependency required)."""
    path = Path(env_path) if env_path else Path(__file__).resolve().parent / ".env"
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_env_file()

_POOL = None


def _build_db_config():
    config = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", "db10"),
        "charset": "utf8mb4",
        "use_unicode": True,
        "autocommit": False,
    }
    if os.getenv("DB_SSL", "").lower() in ("1", "true", "yes"):
        config["ssl_disabled"] = False
    return config


def get_pool():
    """Return (and lazily initialize) the MySQL connection pool."""
    global _POOL
    if _POOL is None:
        _POOL = pooling.MySQLConnectionPool(
            pool_name="competency_pool",
            pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
            pool_reset_session=True,
            **_build_db_config(),
        )
    return _POOL


@contextmanager
def get_connection():
    """Yield a pooled MySQL connection and always return it to the pool."""
    conn = get_pool().get_connection()
    try:
        yield conn
    finally:
        if conn.is_connected():
            conn.close()


@contextmanager
def get_cursor(dictionary=True, commit=False):
    """Yield a buffered MySQL cursor with automatic commit/rollback."""
    with get_connection() as conn:
        cursor = conn.cursor(dictionary=dictionary, buffered=True)
        try:
            yield cursor
            if commit:
                conn.commit()
        except Exception:
            if commit:
                conn.rollback()
            raise
        finally:
            cursor.close()


def check_db_health():
    """Return (ok: bool, info: str) for health check endpoint."""
    try:
        with get_cursor(dictionary=True) as cursor:
            cursor.execute("SELECT DATABASE() AS db, 1 AS ok")
            row = cursor.fetchone()
            return True, row.get("db", "")
    except Exception as exc:
        return False, str(exc)


def init_db(schema_path=None):
    """Ensure database tables exist (safe to run repeatedly)."""
    path = Path(schema_path) if schema_path else Path(__file__).resolve().parent / "schema.sql"
    if not path.exists():
        raise FileNotFoundError(f"Schema file not found: {path}")

    config = _build_db_config()
    db_name = config["database"]

    # Ensure database exists first (connect without selecting database)
    bootstrap_cfg = {k: v for k, v in config.items() if k != "database"}
    bootstrap_conn = mysql.connector.connect(**bootstrap_cfg)
    try:
        cur = bootstrap_conn.cursor()
        cur.execute(
            f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        bootstrap_conn.commit()
        cur.close()
    finally:
        bootstrap_conn.close()

    # Apply table statements inside the configured database
    raw_sql = path.read_text(encoding="utf-8")
    statements = []
    for chunk in raw_sql.split(";"):
        lines = [
            line for line in chunk.splitlines()
            if line.strip() and not line.strip().startswith("--")
        ]
        stmt = "\n".join(lines).strip()
        if not stmt:
            continue
        upper = stmt.upper()
        if upper.startswith("CREATE DATABASE") or upper.startswith("USE "):
            continue
        statements.append(stmt)

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            for stmt in statements:
                cur.execute(stmt)
            conn.commit()
        finally:
            cur.close()

    # Upgrade existing `users` table if created before `updated_at` was added
    with get_connection() as conn:
        cur = conn.cursor(dictionary=True, buffered=True)
        try:
            cur.execute("SHOW COLUMNS FROM users LIKE 'updated_at'")
            if not cur.fetchone():
                cur.execute(
                    "ALTER TABLE users "
                    "ADD COLUMN updated_at TIMESTAMP NOT NULL "
                    "DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"
                )
                conn.commit()
        finally:
            cur.close()
