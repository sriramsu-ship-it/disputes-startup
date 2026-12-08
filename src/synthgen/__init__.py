"""Synthetic dispute data generator (Stage 0, v0).

EVERYTHING THIS PACKAGE PRODUCES IS SYNTHETIC. No real person, company, account
or bureau data. The ACDV fixture shape and every code/rating table are
PLACEHOLDERS (verified=false); they are NOT the e-OSCAR schema or code list (U6).
"""

GENERATOR_VERSION = "0.1.0"
# Batch 2 (R-07 v2): the composite generator `synthgen.v2` (v1 letters relabelled under R-07 v2, plus the
# R-60 status, R-61 balance and multi-category strata). v0 / v1 keep their versions because their committed
# fixtures and t1_frozen_v1 must regenerate byte-for-byte (v1 regression baseline).
GENERATOR_VERSION_V2 = "2.0.0"
FIXTURE_SCHEMA_VERSION = "placeholder-acdv-0.1.0"
