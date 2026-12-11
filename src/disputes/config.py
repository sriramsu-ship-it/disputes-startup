"""Runtime settings and PRD 'config' defaults.

Every threshold the PRD marks as config has its PRD default here. In the running app the
effective values live in the `config_versions` table (changes are audited ADMIN events,
R-21); `defaults()` seeds it. Modules take a `Config` argument rather than reading globals,
so tests can pass their own.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Config:
    # R-03 / R-33 attachments
    min_chars_per_page: int = 200
    max_file_mb: int = 10
    max_pages_per_file: int = 50
    max_attachments_per_case: int = 10
    # R-04 repeats
    repeat_window_days: int = 90
    # R-66 item 3 / AC-63.2: an ACDV and a DIRECT dispute on the same account and category received within this many
    # days of each other (either order) are linked as cross-channel duplicates. PM spec value; not a regulatory figure.
    cross_channel_window_days: int = 90
    # R-05 clock
    internal_target_business_days_before_due: int = 3
    at_risk_business_days_before_target: int = 2
    # R-15 LLM budget
    llm_call_timeout_s: float = 60.0
    llm_case_budget_s: float = 90.0
    # 5 = four LLM steps (ADR-005) + one draft retry. PRD R-15 says 4; PM to confirm (agents stage notes).
    llm_max_calls_per_case: int = 5
    llm_retries: int = 1
    # R-12 draft
    narrative_max_words: int = 150
    # R-18 auth
    session_idle_timeout_min: int = 30
    # R-21 audit anchor
    anchor_interval_min: int = 15
    # R-23 / R-31 retention (placeholders; counsel, U10)
    audit_retention_years: int = 7
    non_audit_retention_days: int = 90
    # R-24 instrumentation
    idle_cutoff_s: int = 60
    # R-54 / AC-54.5: comma-separated step types removed from the investigation checklist for this deployment
    # (ADMIN proposal + a different ADMIN's approval, audited). Empty = the full table.
    investigation_checklist_skip: str = ""
    # R-50 try your own letter (sandbox tenants only): per sandbox per UTC day, and at most this many in flight
    sandbox_letters_per_day: int = 20
    sandbox_letters_in_flight: int = 1
    # R-62 client portal: the "Released" tab shows releases from this many days back (PM ruling 2026-12-06)
    blocks_released_days: int = 90
    # R-61 balance: reported vs our record differences up to this many cents count as equal (default 0 = exact).
    # The ledger reconciliation itself is always exact. 0 is allowed (configsvc ZERO_ALLOWED_KEYS).
    balance_tolerance_cents: int = 0
    # R-61 claimed-payment posting lag (PM ruling 2026-12-08 (6)): a claimed payment matches a credit posting dated
    # on the claimed date or up to this many days after it. UNVERIFIED PLACEHOLDER (U60): 7 is a synthetic
    # assumption, not an industry or regulatory figure. 0 is allowed (same day only; configsvc ZERO_ALLOWED_KEYS).
    payment_claim_lag_days: int = 7
    # R-30 pinned model (ADR-006 proposes Anthropic API with ZDR; Sriram to confirm)
    # Default backend is "offline" (no network). The anthropic backend stays off until ZDR is
    # confirmed in writing for the key-holding org (ADR-006 §Consequences, Sriram action).
    llm_model_id: str = "claude-sonnet-5-5"
    # mode: "synthetic" (default) or "live". R-35: live refuses to start with any verified=false table.
    mode: str = "synthetic"

    def with_overrides(self, **kw) -> "Config":
        return replace(self, **kw)


def defaults() -> Config:
    return Config()


@dataclass(frozen=True)
class Settings:
    """Process settings from the environment (never secrets in the repo)."""
    database_url: str = field(default_factory=lambda: os.environ.get(
        "DISPUTES_DATABASE_URL", "postgresql://postgres@127.0.0.1:5432/disputes"))
    session_secret: str = field(default_factory=lambda: os.environ.get(
        "DISPUTES_SESSION_SECRET", "dev-only-not-a-secret"))
    llm_backend: str = field(default_factory=lambda: os.environ.get(
        "DISPUTES_LLM_BACKEND", "offline"))   # "offline" (deterministic, no network) | "anthropic"
    anchor_dir: str = field(default_factory=lambda: os.environ.get(
        "DISPUTES_ANCHOR_DIR", "/tmp/disputes-anchors"))
    # Secure cookies: on by default outside local dev. Hosted deployments must set this to 1.
    cookie_secure: bool = field(default_factory=lambda: os.environ.get(
        "DISPUTES_COOKIE_SECURE", "0") == "1")
    # "dev" | "demo" (hosted, synthetic data only) — demo refuses the default session secret.
    environment: str = field(default_factory=lambda: os.environ.get("DISPUTES_ENV", "dev"))


def settings() -> Settings:
    return Settings()
