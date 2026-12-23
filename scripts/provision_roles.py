"""Provision least-privilege application roles using DATABASE_ADMIN_URL."""

import os
import sys

import psycopg
from psycopg import sql


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is required.")
    return value


def safe_failure_reason(error: Exception) -> str:
    if not isinstance(error, psycopg.OperationalError):
        if isinstance(error, psycopg.Error):
            sqlstate = error.sqlstate or "unknown SQLSTATE"
            primary = error.diag.message_primary if error.diag else None
            if primary:
                return f"{type(error).__name__}: {primary} (SQLSTATE {sqlstate})"
            return f"{type(error).__name__} (SQLSTATE {sqlstate})"
        return type(error).__name__
    message = str(error).casefold()
    if "password authentication failed" in message or "authentication failed" in message:
        return "OperationalError: server rejected credentials"
    if "certificate verify failed" in message or "certificate validation failed" in message:
        return "OperationalError: TLS certificate validation failed"
    if any(
        fragment in message
        for fragment in (
            "could not translate host name",
            "name or service not known",
            "getaddrinfo failed",
            "no such host is known",
            "failed to resolve host",
            "temporary failure in name resolution",
        )
    ):
        return "OperationalError: hostname lookup failed"
    if "timeout expired" in message or "connection timed out" in message:
        return "OperationalError: connection timed out"
    if "connection refused" in message:
        return "OperationalError: connection refused"
    return "OperationalError: connection failed; check endpoint and network access"


def main() -> int:
    admin_url = required("DATABASE_ADMIN_URL")
    if admin_url.startswith("postgresql+psycopg://"):
        admin_url = admin_url.removeprefix("postgresql+psycopg://")
        admin_url = f"postgresql://{admin_url}"
    role_secrets = {
        "rag_app": required("RAG_APP_PASSWORD"),
        "rag_worker": required("RAG_WORKER_PASSWORD"),
    }
    with psycopg.connect(admin_url, connect_timeout=10, prepare_threshold=None) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            database = cursor.fetchone()[0]
            for role, password in role_secrets.items():
                cursor.execute(
                    "SELECT 1 FROM pg_roles WHERE rolname = %s",
                    (role,),
                )
                exists = cursor.fetchone() is not None
                if exists:
                    statement = sql.SQL(
                        "ALTER ROLE {} WITH LOGIN PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(password))
                else:
                    statement = sql.SQL(
                        "CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                        "NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(password))
                cursor.execute(statement)
                cursor.execute(
                    sql.SQL("ALTER ROLE {} SET statement_timeout = '30s'").format(
                        sql.Identifier(role)
                    )
                )
                cursor.execute(
                    sql.SQL("ALTER ROLE {} SET lock_timeout = '5s'").format(sql.Identifier(role))
                )
                cursor.execute(
                    sql.SQL("ALTER ROLE {} SET idle_in_transaction_session_timeout = '30s'").format(
                        sql.Identifier(role)
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        sql.Identifier(database), sql.Identifier(role)
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role))
                )

            cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            cursor.execute(
                """
                SELECT r.rolname, r.rolsuper, r.rolcreatedb, r.rolcreaterole,
                       r.rolreplication, r.rolbypassrls,
                       COALESCE(array_agg(parent.rolname ORDER BY parent.rolname)
                           FILTER (WHERE parent.rolname IS NOT NULL), ARRAY[]::name[])
                FROM pg_roles r
                LEFT JOIN pg_auth_members m ON m.member = r.oid
                LEFT JOIN pg_roles parent ON parent.oid = m.roleid
                WHERE r.rolname IN ('rag_app', 'rag_worker')
                GROUP BY r.rolname, r.rolsuper, r.rolcreatedb, r.rolcreaterole,
                         r.rolreplication, r.rolbypassrls
                ORDER BY r.rolname
                """
            )
            roles = cursor.fetchall()
            for role in roles:
                print(
                    f"role={role[0]} superuser={role[1]} createdb={role[2]} "
                    f"createrole={role[3]} replication={role[4]} bypassrls={role[5]} "
                    f"memberships={','.join(role[6]) or '(none)'}"
                )
                if any(role[1:6]) or role[6]:
                    raise RuntimeError(
                        f"{role[0]} has elevated role attributes or memberships; "
                        "review and remove them with an authorized database owner."
                    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Role provisioning failed: {safe_failure_reason(exc)}.", file=sys.stderr)
        raise SystemExit(1) from None
