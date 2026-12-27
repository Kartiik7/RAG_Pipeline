from collections.abc import Iterable

IDENTITY_EXCEPTION_TABLES = frozenset(
    {"users", "identities", "sessions", "auth_flows", "quota_usage", "stored_blobs"}
)
TENANT_ROOT_TABLES = frozenset({"workspaces"})


def tenant_table_violations(rows: Iterable[tuple[str, bool, bool, int, bool]]) -> list[str]:
    """Return tenant tables lacking forced RLS, policies, or PUBLIC-safe ACLs."""
    violations: list[str] = []
    for table, enabled, forced, policy_count, public_grant in rows:
        if not enabled or not forced or policy_count == 0 or public_grant:
            violations.append(table)
    return violations


def unclassified_unscoped_tables(table_names: Iterable[str]) -> list[str]:
    """Return unscoped application tables outside the identity and tenant-root sets."""
    return sorted(set(table_names) - IDENTITY_EXCEPTION_TABLES - TENANT_ROOT_TABLES)


def cross_tenant_policy_tables(
    rows: Iterable[tuple[str, str | None, str | None]],
) -> set[str]:
    """Return tables with a rag_worker policy that has no tenant or user context predicate."""
    tables: set[str] = set()
    for table, using_clause, check_clause in rows:
        for predicate in (using_clause, check_clause):
            if predicate is None or not predicate.strip():
                continue
            normalized = predicate.casefold()
            if "current_tenant_id()" not in normalized and "current_user_id()" not in normalized:
                tables.add(table)
                break
    return tables
