"""Demo labels on cases (R-49 "Guided", R-50 "Your letter"). OWNER: demo agent. Display only."""
from __future__ import annotations


def labels_for(conn, *, tenant_id: str, case_ids) -> dict[str, dict]:
    """{case_id: {label, key, title, description}} for the given cases of one tenant."""
    ids = [c for c in case_ids if c]
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT case_id, label, label_key, title, description FROM case_labels "
        "WHERE tenant_id = %s AND case_id = ANY(%s)", (tenant_id, ids)).fetchall()
    return {r["case_id"]: {"label": r["label"], "key": r["label_key"], "title": r["title"],
                           "description": r["description"]} for r in rows}


def label_for(conn, *, tenant_id: str, case_id: str) -> dict | None:
    return labels_for(conn, tenant_id=tenant_id, case_ids=[case_id]).get(case_id)


def with_labels(conn, *, tenant_id: str, rows) -> list[dict]:
    """Rows (dicts with case_id) with a `demo` key added (None when unlabelled)."""
    rows = [dict(r) for r in rows]
    lab = labels_for(conn, tenant_id=tenant_id, case_ids=[r["case_id"] for r in rows])
    for r in rows:
        r["demo"] = lab.get(r["case_id"])
    return rows
