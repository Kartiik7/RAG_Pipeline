from collections.abc import Iterable


def tenant_table_violations(rows: Iterable[tuple[str, bool, bool, int, bool]]) -> list[str]:
    """Return tenant tables lacking forced RLS, policies, or PUBLIC-safe ACLs."""
    violations: list[str] = []
    for table, enabled, forced, policy_count, public_grant in rows:
        if not enabled or not forced or policy_count == 0 or public_grant:
            violations.append(table)
    return violations
