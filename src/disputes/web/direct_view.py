"""R-63 / R-66 item 3 view models: channel tag, Direct header (route, Our reference, contact block), cross-channel
banner, side-by-side compare and the correspondence panel. OWNER: web. ALL DATA SYNTHETIC.

Contact block (PM ruling 2026-12-08 (1)): SPECIALIST and SUPERVISOR see name, city and state, with street and phone
masked behind the audited Show (UXF-4, CASE_FIELD_REVEALED field consumer_contact). Every other staff role sees the
masked block without Show; CLIENT_VIEWER sees initials only (`client_initials`).
"""
from __future__ import annotations

from datetime import date, datetime

from disputes import direct_cases as dc
from disputes.domain import ArtifactKind, Role
from disputes.web.pii import MASK, mask_name

CONTACT_REVEAL_ROLES = (Role.SPECIALIST, Role.SUPERVISOR)
_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CHANNEL_WORDS = {"DIRECT": "Direct", "ACDV": "ACDV"}


def _d(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def day(v, year: bool = False) -> str:
    x = _d(v)
    if x is None:
        return ""
    return f"{x.day} {_MON[x.month - 1]}" + (f" {x.year}" if year else "")


def channel_word(ch: str | None) -> str:
    return CHANNEL_WORDS.get(ch or "", ch or "—")


def route_words(route: str | None) -> str:
    return dc.ROUTE_WORDS.get(route or "", "an unknown route")


def mask_street(street: str | None) -> str:
    if not street:
        return ""
    parts = str(street).split()
    tail = " ".join(p for p in parts if not any(ch.isdigit() for ch in p))
    return f"{MASK} {tail}".strip()


def mask_phone(phone: str | None) -> str:
    digits = [c for c in str(phone or "") if c.isdigit()]
    return f"(•••) •••-{''.join(digits[-2:])}" if digits else ""


def contact_view(contact: dict | None, role: Role, revealed: bool) -> dict | None:
    if not contact:
        return None
    full = revealed and role in CONTACT_REVEAL_ROLES
    place = ", ".join(x for x in (contact.get("city"), contact.get("state")) if x)
    return {"name": contact.get("name") or "—", "place": place,
            "street": contact.get("street") if full else mask_street(contact.get("street")),
            "zip": contact.get("zip") if full else None,
            "phone": contact.get("phone") if full else mask_phone(contact.get("phone")),
            "revealed": full, "can_reveal": role in CONTACT_REVEAL_ROLES and not full}


def client_initials(contact: dict | None) -> str:
    return mask_name((contact or {}).get("name")) or "—"


def due_rule(conn, case: dict, intake: dict) -> dict | None:
    """The rule behind the current due date: the person-recorded extension if any, else the intake table rule."""
    if case.get("channel") != "DIRECT":
        return None
    ext = dc.extension_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    rule = (ext or {}).get("rule") or (intake or {}).get("due_date_rule")
    if not rule:
        return None
    from disputes.intake import direct as dd
    return {**rule, "words": dd.explain(rule)}


def link_banners(conn, case: dict) -> list[dict]:
    out = []
    for lk in dc.links_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"]):
        o, basis = lk["other"], lk["basis"] or {}
        if lk["kind"] == "CROSS_CHANNEL":
            why = (f"same account, same category, within {basis.get('window_days')} days "
                   f"({basis.get('days_apart')} days apart)")
        else:
            why = "a follow-up letter that arrived after the earlier case closed"
        out.append({"case_id": o["case_id"], "kind": lk["kind"], "channel": channel_word(o["channel"]),
                    "cra": o.get("cra"), "received": day(o.get("date_received")), "why": why})
    return out


def direct_header(conn, b, role: Role, revealed_contact: bool = False) -> dict | None:
    case = b.case
    if case.get("channel") != "DIRECT":
        return None
    dispute = b.get(ArtifactKind.DISPUTE) or {}
    return {"route": route_words(case.get("intake_route")), "received": day(case.get("date_received")),
            "reference": case.get("control_number"),
            "contact": contact_view(dispute.get("consumer_contact"), role, revealed_contact),
            "due_rule": due_rule(conn, case, b.get(ArtifactKind.INTAKE) or {})}


def correspondence_panel(conn, case: dict, open_id: int | None = None) -> dict | None:
    if case.get("channel") != "DIRECT":
        return None
    items = dc.correspondence_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    rows = [{"what": "Letter", "when": day(case.get("date_received")), "original": True, "new": False}]
    for c in items:
        n = len(c.get("attachments") or [])
        rows.append({"corr_id": c["corr_id"], "original": False, "new": c["opened_at"] is None,
                     "what": "Letter" + (f" and {n} document{'s' if n != 1 else ''}" if n else ""),
                     "when": day(c["date_received"]), "route": route_words(c.get("intake_route")),
                     "text": c.get("portal_text") if c["corr_id"] == open_id else None,
                     "attachments": c.get("attachments") if c["corr_id"] == open_id else None,
                     "opened": f"{c['opened_by']}, {day(c['opened_at'])}" if c.get("opened_at") else None})
    return {"rows": rows, "any_new": any(r["new"] for r in rows)}


# ---------------------------------------------------------------- compare view (UX-66.3b)
def _side(conn, case: dict) -> dict:
    from disputes.web import casedata as cd
    from disputes.web import categories_view as cv
    from disputes.web.views import OUTCOME_LABELS, cycles_words
    b = cd.load_bundle(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    claims = [c.get("quote") for c in b.claims if c.get("quote")]
    months = sorted({m for c in b.claims for m in (c.get("months") or [])})
    docs = [{"name": a.get("file_name") or a.get("attachment_id"), "sha256": a.get("sha256")} for a in b.attachments]
    docs += [{"name": x.get("file_name"), "sha256": x.get("sha256")}
             for c in dc.correspondence_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
             for x in (c.get("attachments") or [])]
    out = case.get("final_outcome") or case.get("proposed_outcome")
    closed = case.get("state") in dc.CLOSED_STATES
    return {"case_id": case["case_id"], "channel": channel_word(case["channel"]), "cra": case.get("cra"),
            "received": day(case.get("date_received")),
            "disputed": cv.category_words(case.get("categories") or ()) + (f", {cycles_words(months)}" if months else ""),
            "claims": claims, "docs": docs,
            "outcome": (f"{OUTCOME_LABELS.get(out, out)}, {day(case.get('updated_at'))}" if closed and out
                        else "— (open)" + (f", proposed {OUTCOME_LABELS.get(out, out)}" if out else ""))}


def new_information(this: dict, other: dict) -> list[str]:
    """Documents or claims in this case absent from the linked one (by document hash, claim text). Deterministic."""
    seen_docs = {d["sha256"] for d in other["docs"] if d.get("sha256")}
    seen_claims = {(c or "").strip().lower() for c in other["claims"]}
    out = [f"Document not in the earlier case: {d['name']}" for d in this["docs"]
           if d.get("sha256") and d["sha256"] not in seen_docs]
    out += [f"Claim not in the earlier case: “{c}”" for c in this["claims"]
            if (c or "").strip().lower() not in seen_claims]
    return out


def compare(conn, case: dict, other: dict) -> dict:
    a, b = _side(conn, case), _side(conn, other)
    return {"this": a, "other": b, "new_info": new_information(a, b)}
