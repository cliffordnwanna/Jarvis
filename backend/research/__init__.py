"""Deep research (Phase 1), behind JARVIS_RESEARCH=1 (default off). See docs/RESEARCH_PHASE1.md.

The model plans and reads; code decides what counts as evidence. A claim reaches an answer only if (1) its quote appears verbatim in a page this
run actually fetched, (2) every number in the claim is in that quote, and (3) a verifier agrees the page is about the same thing asked.
"""
