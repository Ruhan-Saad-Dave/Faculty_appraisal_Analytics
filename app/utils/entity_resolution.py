"""
PBAS Analytics — Canonical Entity Resolution & Taxonomy Normalization Engine
============================================================================
Solves dirty free-text categorical explosion across research & publication tables
(e.g., 'q1', 'Q1', 'quarter1', 'quarter 1', 'Scopus, Q1', '(Q1,IF-3.9)SCIE,Scopus' -> 'Q1';
'springer', 'Springer Nature', 'International (Springer Nature Singapore)' -> 'Springer';
'DYPIU', 'DYPIU Seed Money', 'D Y PATIL INTERNATIONAL UNIVERISTY', 'R & D Cell,DYPIU' -> 'DYPIU (Internal / Seed Grant)').

Architecture:
  1. Text Hygiene & Null/Placeholder folding ('NA', 'nil', '-', 'none', '0' -> canonical missing)
  2. Deterministic Rule + Regex Taxonomy Resolvers for all PBAS research dimensions
  3. Residual Fuzzy Entity Clustering (token normalization + difflib similarity >= 0.86)
     for long-tail free-text entities (industry partners, external agencies, publishers).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from typing import Dict, Iterable, List, Optional


NULL_LIKE_TOKENS = frozenset({
    "", "-", "--", "---", ".", "..", "0", "na", "n/a", "n.a", "n.a.",
    "nil", "none", "null", "not applicable", "not available",
    "unspecified", "unknown", "no", "not specified", "y", "yes",
})

UNINDEXED_TOKENS = frozenset({
    "", "-", "--", "0", "na", "n/a", "n.a", "nil", "none", "null",
    "unindexed", "not indexed", "non indexed", "non-indexed", "not applicable",
    "no", "not specified", "unspecified",
})

# Compile quartile extraction patterns:
# Matches: Q1, q-1, Q 1, quarter 1, quarter1, quartile 1, quartile-1, 1st quartile, tier 1, etc.
_QUARTILE_PATTERNS = (
    (re.compile(r"(?:^|[\s,;/()\[\]:\-–—])(?:q\s*[-:]?\s*1|quarter\s*[-:]?\s*1|quartile\s*[-:]?\s*1|1st\s+quartile|first\s+quartile)(?:$|[\s,;/()\[\]:\-–—.])", re.IGNORECASE), "Q1"),
    (re.compile(r"(?:^|[\s,;/()\[\]:\-–—])(?:q\s*[-:]?\s*2|quarter\s*[-:]?\s*2|quartile\s*[-:]?\s*2|2nd\s+quartile|second\s+quartile)(?:$|[\s,;/()\[\]:\-–—.])", re.IGNORECASE), "Q2"),
    (re.compile(r"(?:^|[\s,;/()\[\]:\-–—])(?:q\s*[-:]?\s*3|quarter\s*[-:]?\s*3|quartile\s*[-:]?\s*3|3rd\s+quartile|third\s+quartile)(?:$|[\s,;/()\[\]:\-–—.])", re.IGNORECASE), "Q3"),
    (re.compile(r"(?:^|[\s,;/()\[\]:\-–—])(?:q\s*[-:]?\s*4|quarter\s*[-:]?\s*4|quartile\s*[-:]?\s*4|4th\s+quartile|fourth\s+quartile)(?:$|[\s,;/()\[\]:\-–—.])", re.IGNORECASE), "Q4"),
)


def clean_text(value: object) -> str:
    """Normalize unicode, strip smart quotes, collapse whitespace."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value))
    s = s.replace("\u201c", "").replace("\u201d", "").replace("\u2018", "'").replace("\u2019", "'")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def is_null_like(value: object) -> bool:
    s = clean_text(value).lower().strip(" .,:;-–—")
    return s in NULL_LIKE_TOKENS or not s


# ---------------------------------------------------------------------------
# 1. Journal Indexing & Quartile Entity Resolution
# ---------------------------------------------------------------------------

def extract_quartile(value: object) -> Optional[str]:
    """Extract canonical quartile ('Q1'..'Q4') from any messy indexing string."""
    s = clean_text(value)
    if not s:
        return None
    for pat, label in _QUARTILE_PATTERNS:
        if pat.search(s):
            return label
    # Catch glued forms like 'Q1SCIE' or 'SCOPUSQ2' or 'quarter1'
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    m = re.search(r"(?:quartile|quarter|q)([1-4])(?![0-9])", compact)
    if m:
        return f"Q{m.group(1)}"
    return None


def normalize_journal_indexing(value: object, *, missing_label: str = "Unindexed / Missing") -> str:
    """
    Resolve messy journal indexing & quartile entries into a clean canonical taxonomy:
      Q1 | Q2 | Q3 | Q4 | SCI | SCOPUS | ESCI | UGC-CARE | ABDC |
      Peer-Reviewed / Other | Under Process | Unindexed / Missing
    """
    s = clean_text(value)
    low = s.lower().strip(" .,:;-–—")
    if not low or low in UNINDEXED_TOKENS:
        return missing_label

    # 1. Quartile takes top analytical priority (unifies 'q1', 'Q1', 'quarter 1', 'Scopus, Q1', '(Q1,IF-3.9)SCIE,Scopus')
    quartile = extract_quartile(s)
    if quartile:
        return quartile

    # 2. Emerging Sources Citation Index (check before generic SCI because 'esci' contains 'sci')
    if re.search(r"\besci\b", low) or "emerging source" in low:
        return "ESCI"

    # 3. SCI / SCIE / Web of Science
    if (
        re.search(r"\b(?:scie|sci|ssci|ahci|wos)\b", low)
        or "science citation" in low
        or "web of science" in low
        or "web of sciences" in low
        or "clarivate" in low
    ):
        return "SCI"

    # 4. Scopus
    if "scopus" in low or "scimago" in low or "sjr" in low:
        return "SCOPUS"

    # 5. UGC / UGC-CARE
    if "ugc" in low or "care list" in low or "care-list" in low:
        return "UGC-CARE"

    # 6. ABDC
    if "abdc" in low:
        return "ABDC"

    # 7. Under Process / Communicated / In Progress (with no known index attached)
    if any(tok in low for tok in ("in process", "under process", "inprogress", "in progress", "under review", "communicated", "submitted", "inprcoess")):
        return "Under Process"

    # 8. Peer-Reviewed / Refereed / PubMed / DOAJ / Google Scholar / IEEE / Proceedings
    if any(tok in low for tok in (
        "peer", "refereed", "refreed", "referred", "doaj", "pubmed", "google scholar",
        "crossref", "issn", "ieee", "springer", "elsevier", "wiley", "proceeding",
        "international", "national", "index", "ebsco", "proquest", "jstor", "copernicus",
    )):
        return "Peer-Reviewed / Other"

    return "Peer-Reviewed / Other"


def is_indexed_journal(value: object) -> bool:
    """Return True if a journal publication has a real indexing/quartile value."""
    cat = normalize_journal_indexing(value)
    return cat not in ("Unindexed / Missing", "Under Process")


# ---------------------------------------------------------------------------
# 2. Book Publisher Entity Resolution
# ---------------------------------------------------------------------------

_PUBLISHER_RULES = (
    (("springer", "lecture notes in networks", "lecture notes in computer", "lnns", "lncs"), "Springer"),
    (("taylor", "crc press", "routledge", "francis"), "Taylor & Francis / CRC Press"),
    (("elsevier", "academic press", "sciencedirect"), "Elsevier"),
    (("wiley", "john wiley"), "Wiley"),
    (("ieee",), "IEEE"),
    (("igi global", "igi-global"), "IGI Global"),
    (("sage pub", "sage india", "sage journal", "sage "), "SAGE"),
    (("oxford university", "oup"), "Oxford University Press"),
    (("cambridge university", "cup"), "Cambridge University Press"),
    (("pearson",), "Pearson"),
    (("mcgraw", "mc-graw"), "McGraw Hill"),
    (("apple academic",), "Apple Academic Press"),
    (("nova science",), "Nova Science Publishers"),
    (("scitus", "bentham"), "Bentham Science"),
    (("technical publication", "tech-max", "techmax", "nirali"), "Technical / Regional Publications"),
)


def normalize_publisher(value: object) -> str:
    """Resolve messy publisher strings into canonical publisher names."""
    s = clean_text(value)
    low = s.lower().strip(" .,:;-–—")
    if not low or low in NULL_LIKE_TOKENS:
        return "Not Specified"

    # Check known major academic publishers first (even if wrapped like 'International (Springer Nature Singapore)')
    for keywords, canonical in _PUBLISHER_RULES:
        if any(kw in low for kw in keywords):
            return canonical

    if low == "sage":
        return "SAGE"

    # Collapse generic scope-only entries typed into the publisher box
    compact = re.sub(r"[^a-z]", "", low)
    if compact in (
        "international", "internationalpublication", "internationalpublications",
        "internationalpublisher", "internationalpublishers", "internationalbook",
        "internationalacademicprofessionalpublisher", "internationalscopusindexedbook",
        "interenational",
    ) or (
        "international" in low
        and not any(x in low for x in ("scientific international", "house", "press", "india", "global", "university"))
        and len(low) <= 45
    ):
        return "International Publisher (General)"

    if compact in (
        "national", "nationalpublication", "nationalpublications",
        "nationalpublisher", "nationalpublishers", "indian", "india",
    ):
        return "National Publisher (General)"

    if compact in ("local", "localpublisher", "localpublishers", "regional", "regionalpublisher"):
        return "Local / Regional Publisher"

    if compact in ("bookchapter", "book", "chapter", "researcharticle", "article"):
        return "Not Specified"

    # Clean up wrappers like 'National : Integrated Publications' -> 'Integrated Publications'
    cleaned = re.sub(r"^(?:international|national|local)\s*[:\-–—]\s*", "", s, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*\)\)+$", ")", cleaned).strip(" .,:;-–—")
    return cleaned or "Not Specified"


# ---------------------------------------------------------------------------
# 3. Funding & Award Agency Entity Resolution
# ---------------------------------------------------------------------------

_AGENCY_RULES = (
    # DYPIU Internal / Seed / R&D / CISR variants
    (("dypiu", "d y patil international", "dy patil international", "d. y. patil international", "d.y. patil international", "intramural", "seed money", "seed grant", "r & d cell", "r&d cell", "research development cell", "cisr", "centre for interdisciplina"), "DYPIU (Internal / Seed Grant)"),
    # Indian Government Research Agencies
    (("anrf", "anusandhan national research"), "ANRF (Govt. of India)"),
    (("serb", "science and engineering research board"), "DST-SERB"),
    (("department of science", "dst"), "DST (Govt. of India)"),
    (("department of biotechnology", "dbt"), "DBT (Govt. of India)"),
    (("icmr", "indian council of medical"), "ICMR"),
    (("icssr", "indian council of social science"), "ICSSR"),
    (("aicte",), "AICTE"),
    (("ugc", "university grants commission"), "UGC"),
    (("csir", "council of scientific"), "CSIR"),
    (("drdo",), "DRDO"),
    (("isro",), "ISRO"),
    (("ministry of education", "moe ", "moe-", "moe"), "MoE (Govt. of India)"),
    (("maharashtra", "maharastra", "state government", "govt of maharashtra", "central and state gov"), "State / Govt. of Maharashtra"),
    # International / Academic Bodies
    (("ieee",), "IEEE"),
    (("springer",), "Springer"),
    (("elsevier",), "Elsevier"),
    (("coursera",), "Coursera"),
    (("sae india", "saeindia"), "SAE India"),
    (("wellcome trust",), "Wellcome Trust"),
)


def normalize_funding_agency(value: object) -> str:
    """Resolve messy funding / awarding agency names into clean canonical organizations."""
    s = clean_text(value)
    low = s.lower().strip(" .,:;-–—")
    if not low or low in NULL_LIKE_TOKENS:
        return "Unspecified"

    # Strip trailing status notes like 'DYPIU (under review)'
    low_clean = re.sub(r"\s*\((?:under review|pending|submitted|approved|sanctioned)\)\s*", " ", low).strip()

    for keywords, canonical in _AGENCY_RULES:
        for kw in keywords:
            if len(kw) <= 4 and kw.isalpha():
                if re.search(rf"\b{re.escape(kw)}\b", low_clean):
                    return canonical
            elif kw in low_clean:
                return canonical

    # Normalize common corporate spelling/location noise for remaining industry partners
    cleaned = re.sub(r"\s*\((?:under review|pending|submitted)\)\s*", "", s, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\bEnterprizes\b", "Enterprises", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r",?\s*\bPune\b\.?$", "", cleaned, flags=re.IGNORECASE).strip(" ,.-")
    cleaned = re.sub(r"\bPvt\.?\s*Ltd\.?\b", "Pvt. Ltd.", cleaned, flags=re.IGNORECASE)
    return cleaned or "Unspecified"


# ---------------------------------------------------------------------------
# 4. Patent / IPR Status & Scope Entity Resolution
# ---------------------------------------------------------------------------

def normalize_patent_status(raw_status: object) -> str:
    """Resolve messy patent/IPR statuses & typos into 6 canonical stages."""
    s = clean_text(raw_status).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Unknown"
    if any(k in s for k in ("grant", "register", "award", "sealed")):
        return "Granted"
    if any(k in s for k in ("reject", "refus", "abandon", "withdraw")):
        return "Rejected"
    if any(k in s for k in ("expir", "laps")):
        return "Expired"
    # Note: 'Submitted, will be published in June' is Filed/Submitted, NOT Published yet!
    if any(k in s for k in ("will be publish", "ready for pub", "under process")):
        return "Pending"
    if any(k in s for k in ("pub", "fer ", "fer-", "genrated", "generated", "accept", "receiv")):
        return "Published"
    if any(k in s for k in ("fil", "fill", "efill", "e-fill", "submit", "appli", "appl", "provision", "novelty", "search report")):
        return "Filed"
    if any(k in s for k in ("pend", "wait", "process", "review", "under", "exam")):
        return "Pending"
    return "Unknown"


def normalize_patent_scope(raw_scope: object, fallback_type: object = None) -> str:
    """Resolve patent/IPR geographic scope into Domestic | International | Unknown."""
    combined = f"{clean_text(raw_scope)} {clean_text(fallback_type)}".strip().lower()
    if not combined or combined in NULL_LIKE_TOKENS:
        return "Unknown"
    if any(k in combined for k in (
        "international", "interenational", "foreign", "global", "pct", "wipo",
        "uk ", "u.k", "us ", "usa", "u.s.", "ep ", "europe", "eu ", "australia", "germany", "japan", "canada",
    )) or combined in ("uk", "us", "ep", "eu"):
        return "International"
    if any(k in combined for k in ("domestic", "national", "india", "indian")):
        return "Domestic"
    return "Unknown"


# ---------------------------------------------------------------------------
# 5. Project Status & Role Entity Resolution
# ---------------------------------------------------------------------------

def normalize_project_status(raw_status: object) -> str:
    """Resolve messy project statuses & typos ('INPRCOESS', 'Running', 'on going no funding')."""
    s = clean_text(raw_status).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Unknown"
    if any(k in s for k in ("complet", "finish", "done", "conclud")):
        return "Completed"
    if any(k in s for k in ("sanc", "approve", "grant", "award", "funded")):
        return "Sanctioned"
    if any(k in s for k in (
        "ongoi", "on going", "on-going", "running", "in progress", "in process",
        "inprocess", "inprcoess", "active", "current", "started", "underway",
    )):
        return "Ongoing"
    if any(k in s for k in ("submit", "revision", "evaluat", "review")):
        return "Submitted"
    if any(k in s for k in ("propos", "applied", "draft")):
        return "Proposed"
    if any(k in s for k in ("reject", "refus", "declin")):
        return "Rejected"
    if any(k in s for k in ("close", "terminat")):
        return "Closed"
    return "Unknown"


def normalize_project_role(raw_role: object) -> str:
    """Resolve messy project roles ('PI', 'COPI', 'Co-PI', 'Co PI', 'Supervisior', 'Mentor')."""
    s = clean_text(raw_role).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Other"
    compact = re.sub(r"[^a-z]", "", s)
    if compact in ("copi", "coprincipal", "coprincipalinvestigator") or "co-pi" in s or "co pi" in s or "co-principal" in s:
        return "Co-Principal Investigator"
    if compact in ("coinvestigator", "coi") or "co-investigator" in s or "co investigator" in s:
        return "Co-Investigator"
    if compact == "pi" or "principal" in s or "project leader" in s or "lead investigator" in s:
        return "Principal Investigator"
    if "consult" in s:
        return "Consultant"
    if "mentor" in s or "supervis" in s or "guide" in s or "director" in s:
        return "Mentor / Supervisor"
    if any(k in s for k in ("member", "team", "researcher", "fellow", "associate")):
        return "Team Member"
    return "Other"


# ---------------------------------------------------------------------------
# 6. Conference Type, Event/Award Level & ICT Quadrant Resolution
# ---------------------------------------------------------------------------

def normalize_event_level(raw_level: object) -> str:
    """Resolve messy conference/award level strings into 6 canonical tiers."""
    s = clean_text(raw_level).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Unspecified"
    if any(k in s for k in ("international", "interenational", "global", "world", "scopus", "ieee", "foreign")):
        return "International"
    if any(k in s for k in ("national", "domestic", "india", "all india")):
        return "National"
    if "state" in s or "regional" in s:
        return "State"
    if any(k in s for k in ("university", "dypiu", "institute", "institutional", "college", "campus")):
        return "University / Institutional"
    if "depart" in s or "school" in s:
        return "Departmental"
    return "Other"


def normalize_conference_type(raw_type: object) -> str:
    """Resolve 120+ raw conference/FDP activity strings into 6 canonical buckets."""
    s = clean_text(raw_type).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Unspecified"
    if any(k in s for k in ("fdp", "sttp", "faculty development", "short term training")):
        return "FDP / STTP"
    if any(k in s for k in ("resource person", "keynote", "invited", "speaker", "session chair", "chair", "expert", "reviewer", "judge", "panelist")):
        return "Resource Person / Speaker / Chair"
    if any(k in s for k in ("paper", "proceeding", "article", "publish", "present", "research")):
        return "Paper Presentation / Publication"
    if any(k in s for k in ("workshop", "seminar", "webinar", "training", "symposium", "bootcamp", "hackathon", "colloquium")):
        return "Workshop / Seminar / Training"
    if any(k in s for k in ("conference", "congerence", "coference", "attend", "participat", "online", "offline", "physical", "hybrid")):
        return "Conference Participation"
    return "Other"


def normalize_ict_quadrant(raw_quadrant: object) -> str:
    """Resolve messy SWAYAM/ICT 4-quadrant labels ('1', 'I', '2', 'II - Reading materials', 'Quadrant IV')."""
    s = clean_text(raw_quadrant).lower()
    if not s or s in NULL_LIKE_TOKENS:
        return "Unspecified"
    found = set()
    if re.search(r"\b(?:iv|4|quadrant\s*4|quadrant\s*iv|self[\s-]*assessment)\b", s):
        found.add("IV")
    if re.search(r"\b(?:iii|3|quadrant\s*3|quadrant\s*iii|discussion)\b", s):
        found.add("III")
    if re.search(r"\b(?:ii|2|quadrant\s*2|quadrant\s*ii|e[\s-]*content|reading)\b", s):
        found.add("II")
    if re.search(r"\b(?:i|1|quadrant\s*1|quadrant\s*i|e[\s-]*tutorial|video)\b", s):
        found.add("I")
    if len(found) > 1:
        return "Multiple Quadrants"
    if "I" in found:
        return "Quadrant I (e-Tutorial)"
    if "II" in found:
        return "Quadrant II (e-Content)"
    if "III" in found:
        return "Quadrant III (Discussion / Web)"
    if "IV" in found:
        return "Quadrant IV (Self-Assessment)"
    return "Other"


# ---------------------------------------------------------------------------
# 7. Residual Fuzzy Entity Clustering (Typo & Punctuation Deduplication)
# ---------------------------------------------------------------------------

def _fingerprint(label: str) -> str:
    """Sorted alphanumeric token fingerprint for near-duplicate entity clustering."""
    s = clean_text(label).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    tokens = [t for t in s.split() if t not in ("the", "of", "and", "for", "in", "at", "pvt", "ltd", "inc", "india", "pune")]
    return " ".join(sorted(tokens)) if tokens else s.strip()


def build_fuzzy_entity_map(
    raw_values: Iterable[str],
    threshold: float = 0.86,
) -> Dict[str, str]:
    """
    Deterministic frequency-first fuzzy entity resolver for long-tail names
    (e.g. 'Gtech Enterprises' vs 'Gtech Enterprizes', 'Natural Life Pvt. Ltd.' vs 'Natural-life Pvt. Ltd.').
    Maps each input string to the most frequent representative in its cluster.
    """
    counts = Counter(v for v in raw_values if v)
    ordered = [val for val, _ in counts.most_common()]
    canonicals: List[tuple[str, str]] = []  # (canonical_label, fingerprint)
    mapping: Dict[str, str] = {}

    for val in ordered:
        fp = _fingerprint(val)
        if not fp or len(fp) < 4:
            mapping[val] = val
            continue
        matched = None
        for canon_label, canon_fp in canonicals:
            if fp == canon_fp:
                matched = canon_label
                break
            if abs(len(fp) - len(canon_fp)) <= 4 and SequenceMatcher(None, fp, canon_fp).ratio() >= threshold:
                matched = canon_label
                break
        if matched is not None:
            mapping[val] = matched
        else:
            canonicals.append((val, fp))
            mapping[val] = val

    return mapping


# ---------------------------------------------------------------------------
# 8. Designation, Department Fallback & Safe Currency/Amount Parsing
# ---------------------------------------------------------------------------

def normalize_designation(value: object) -> str:
    """
    Collapse messy free-text designations (e.g. 'Assistant professor',
    'Assistant Professor in SoCSEA', 'Sr. Assistant Professor', 'Professor, hod',
    'Associate Professor, hod (Chemical Dept)', NULL) into clean academic ranks.
    """
    s = clean_text(value)
    low = s.lower().strip(" .,:;-–—")
    if not low or low in NULL_LIKE_TOKENS:
        return "Not Specified"
    if "vice chancellor" in low or low == "vc":
        return "Vice Chancellor"
    if "registrar" in low:
        return "Registrar"
    if "dean" in low:
        return "Dean"
    if "director" in low and "professor" not in low:
        return "Director"
    if "associate professor" in low or "assoc." in low or "assoc prof" in low:
        return "Associate Professor"
    if any(k in low for k in ("sr. assistant", "sr assistant", "senior assistant")):
        return "Senior Assistant Professor"
    if "assistant professor" in low or "asst." in low or "asst prof" in low:
        return "Assistant Professor"
    if "professor" in low or low == "prof":
        return "Professor"
    if "research fellow" in low or "postdoc" in low or "scientist" in low:
        return "Research Fellow"
    if "lecturer" in low or "instructor" in low or "trainer" in low:
        return "Lecturer / Instructor"
    return s


def format_department_label(department: object, school: object) -> str:
    """
    In DYPIU's real data, ~77% of faculty belong directly to a School without a
    sub-department (department IS NULL). Display '<School> (School-level)' instead
    of dumping 177 faculty into a confusing '—' or 'Unassigned' bucket.
    """
    dept = clean_text(department)
    if dept and dept.lower() not in NULL_LIKE_TOKENS and dept != "—":
        return dept
    sch = clean_text(school)
    if sch and sch.lower() not in ("", "unassigned", "administration", "engineering", "non_engineering"):
        return f"{sch} (School-level)"
    return "Unassigned"


def parse_safe_amount(value: object) -> float:
    """Safely parse messy funding amounts ('₹1,50,000', '861669.90', '000', 'NA') to float."""
    if value is None or isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else 0.0
    s = clean_text(value).replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "").strip()
    if not s or s.lower() in NULL_LIKE_TOKENS:
        return 0.0
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return 0.0
    try:
        val = float(m.group(0))
        return val if val >= 0 else 0.0
    except (ValueError, TypeError):
        return 0.0

