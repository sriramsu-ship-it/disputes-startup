"""Stage 4 evaluation harness (PRD R-25, Appendix B). OWNER: evals agent. SYNTHETIC data only.

Lives outside `disputes` on purpose: it reads generator labels and imports synthgen, which platform
code must never do (test_platform_never_imports_synthgen_or_labels).

Tiers: T1 safety set (frozen, generator-labelled), T2 red-team twins, T3 human-labelled set (labelling
tool here; labels come from Sriram). Results are stored with versions and compared to a baseline with a
paired no-new-errors check. Nothing here is a claim about real ACDVs.
"""
