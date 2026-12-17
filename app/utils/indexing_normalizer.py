from app.utils.entity_resolution import normalize_journal_indexing


def normalize_indexing(value: object) -> str:
    """
    Canonical journal indexing & quartile normalizer (backward-compatible entrypoint).
    Unifies Q1/Q2/Q3/Q4, quarter/quartile variants, SCI/SCIE/WoS, Scopus, ESCI, UGC-CARE, ABDC.
    """
    return normalize_journal_indexing(value, missing_label="Not specified")


