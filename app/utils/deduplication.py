"""
Faculty Research Analytics Deduplication & Co-Authored Entity Resolution Utilities.

Solves the real-world multi-author problem where 2+ faculty members from the same
institution submit the SAME journal paper, book, patent, conference paper, or funded
project with slight variations (different capitalization, punctuation, abbreviated
journal names, missing DOI on one copy, hyphenated vs unhyphenated ISBN/File No).

3-Layer Resolution Strategy (Zero Individual Appraisal Penalty):
  Layer 1 — Canonical Identifier Matching (100% precision):
    - DOI (`10.xxxx/...`, stripping `https://doi.org/`)
    - ISBN-10 / ISBN-13 (digits + X only)
    - Patent / Grant Sanction File No (alphanumeric normalized, >= 5 chars)
  Layer 2 — Normalized Title Matching:
    - Strips punctuation, unicode dashes, trailing year tags `(2026)`, extra spaces
    - Merges exact normalized titles (>= 10 chars) even when one co-author omitted DOI/ISSN
      or abbreviated the venue name.
  Layer 3 — High-Confidence Fuzzy Title Clustering (Union-Find):
    - For descriptive titles (>= 18 chars & >= 3 tokens), merges records with combined
      SequenceMatcher + token Jaccard similarity >= 0.86 (or >= 0.80 when same ISSN/venue/agency).
    - Safety Brake: NEVER merges two entries that have DIFFERENT non-empty DOIs, ISBNs,
      or Patent/Grant File Nos (preventing false merges of Part I vs Part II).

Individual faculty members retain 100% of their personal appraisal scores & credits
(`total_distinct_faculty_credits` & `contributors[]`), while institutional totals
(`total_distinct_*`, funding totals) count each unique output exactly once.
"""

from difflib import SequenceMatcher
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import unicodedata

from sqlalchemy import text
from sqlalchemy.orm import Session


_NULL_STRINGS = frozenset({
    "", "none", "n/a", "na", "null", "nil", "-", "--", "none/blank", "not specified", "not available",
})
_DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.IGNORECASE)
_ISSN_RE = re.compile(r"\b(\d{4})[-\s]?(\d{3}[\dXx])\b")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under",
    "between", "through", "during", "about", "using", "based", "study", "analysis",
    "paper", "journal", "international", "conference", "proceedings", "vol", "issue",
})


def safe_clean(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip().lower()


def _is_meaningful(val: Any) -> bool:
    return safe_clean(val) not in _NULL_STRINGS


def extract_canonical_doi(row: Dict[str, Any]) -> str:
    """Extract normalized lowercase DOI (`10.xxxx/...`) from any identifier/title/url field."""
    if not row:
        return ""
    for field in ("canonical_doi", "doi", "doi_no", "issn", "issn_no", "e_issn", "url", "link", "title", "paper_title"):
        raw = row.get(field)
        if not raw:
            continue
        m = _DOI_RE.search(str(raw))
        if m:
            return m.group(1).rstrip(".,;)]").lower()
    return ""


def extract_canonical_isbn(row: Dict[str, Any]) -> str:
    """Extract digits-only ISBN-10 or ISBN-13 (stripping hyphens/spaces/prefixes)."""
    if not row:
        return ""
    for field in ("isbn", "isbn_no", "issn", "issn_no"):
        raw = str(row.get(field) or "")
        if not raw or not _is_meaningful(raw):
            continue
        # Skip if this field is actually a DOI
        if "10." in raw and "/" in raw:
            continue
        digits = re.sub(r"[^0-9Xx]", "", raw).upper()
        if len(digits) in (10, 13):
            return digits
    return ""


def extract_canonical_issn(row: Dict[str, Any]) -> str:
    """Extract normalized 8-char ISSN (`XXXX-XXXX`)."""
    if not row:
        return ""
    for field in ("issn", "issn_no", "e_issn"):
        raw = str(row.get(field) or "")
        if not raw or ("10." in raw and "/" in raw):
            continue
        m = _ISSN_RE.search(raw)
        if m:
            return f"{m.group(1)}-{m.group(2).upper()}"
    return ""


def extract_canonical_file_no(row: Dict[str, Any]) -> str:
    """Normalize patent application numbers or grant sanction order numbers (alphanumeric only)."""
    if not row:
        return ""
    for field in (
        "sanction_order_number",
        "sanction_number",
        "file_number",
        "file_no",
        "patent_number",
        "application_number",
        "project_code",
        "project_id",
    ):
        raw = safe_clean(row.get(field))
        if not raw or raw in _NULL_STRINGS:
            continue
        alnum = re.sub(r"[^a-z0-9]", "", raw)
        if len(alnum) >= 5:
            return alnum
    return ""


def normalize_title_for_matching(title: Any) -> str:
    """Normalize a research/project/book/patent title for reliable cross-faculty matching."""
    if not title:
        return ""
    txt = unicodedata.normalize("NFKD", str(title))
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    txt = txt.lower().strip()
    # Strip trailing year tags like "(2026)" or "[2025]"
    txt = re.sub(r"[\(\[]\s*(?:19|20)\d{2}\s*[\)\]]\s*$", "", txt)
    # Replace punctuation/hyphens/slashes with spaces
    txt = re.sub(r"[^a-z0-9]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _stem_token(word: str) -> str:
    """Light singularization so plural/singular title typos ('System' vs 'Systems') match cleanly."""
    if len(word) >= 5 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) >= 5 and word.endswith("s") and not word.endswith(("ss", "is", "us")):
        return word[:-1]
    return word


def _title_tokens(norm_title: str) -> Set[str]:
    return {_stem_token(w) for w in norm_title.split() if len(w) >= 3 and w not in _STOPWORDS}


def title_similarity_score(norm_a: str, norm_b: str) -> float:
    """Combined SequenceMatcher + token Jaccard similarity in [0.0, 1.0]."""
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0
    seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
    ta = _title_tokens(norm_a)
    tb = _title_tokens(norm_b)
    if ta and tb:
        jaccard = len(ta & tb) / len(ta | tb)
        return round(0.55 * seq_ratio + 0.45 * jaccard, 4)
    return round(seq_ratio, 4)


def _extract_row_title(row: Dict[str, Any]) -> str:
    for k in ("title", "paper_title", "book", "book_title", "patent_title", "project_title", "details"):
        v = row.get(k)
        if _is_meaningful(v):
            return str(v).strip()
    return ""


def _extract_row_venue(row: Dict[str, Any]) -> str:
    for k in ("journal", "journal_name", "publisher", "agency", "funding_agency", "organization", "book"):
        v = row.get(k)
        if _is_meaningful(v):
            return str(v).strip()
    return ""


def _venue_overlap(a: str, b: str) -> float:
    na = normalize_title_for_matching(a)
    nb = normalize_title_for_matching(b)
    if not na or not nb:
        return 0.0
    if na == nb or na in nb or nb in na:
        return 1.0
    ta = {w for w in na.split() if len(w) >= 3}
    tb = {w for w in nb.split() if len(w) >= 3}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _years_compatible(yr_a: str, yr_b: str) -> bool:
    if not yr_a or not yr_b or yr_a == yr_b:
        return True
    nums_a = [int(y) for y in re.findall(r"(?:19|20)\d{2}", yr_a)]
    nums_b = [int(y) for y in re.findall(r"(?:19|20)\d{2}", yr_b)]
    if not nums_a or not nums_b:
        return True
    return abs(min(nums_a) - min(nums_b)) <= 1


def load_verified_doi_map(db: Optional[Session]) -> Dict[str, str]:
    """
    Optional lookup of canonical DOIs discovered by `research_verifications` (Migration 048).
    Maps `normalized_title` -> `canonical_doi` so co-authored entries verified via Crossref/OpenAlex
    merge with 100% accuracy even if one co-author omitted the DOI.
    """
    if db is None:
        return {}
    try:
        from sqlalchemy import inspect as sa_inspect
        bind = db.get_bind()
        if bind is None or not sa_inspect(bind).has_table("research_verifications"):
            return {}
        rows = db.execute(
            text("""
                SELECT title, identifier
                FROM research_verifications
                WHERE status IN ('verified', 'partial_match') AND identifier IS NOT NULL
            """)
        ).fetchall()
        out: Dict[str, str] = {}
        for title_val, ident_val in rows:
            doi = extract_canonical_doi({"doi": ident_val})
            nt = normalize_title_for_matching(title_val)
            if doi and nt and len(nt) >= 10:
                out[nt] = doi
        return out
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Canonical Per-Category Deduplication Keys (Backward-Compatible Signatures)
# ---------------------------------------------------------------------------

def get_journal_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "unknown_title|unknown_year"
    doi = extract_canonical_doi(row)
    if doi:
        return f"doi:{doi}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("paper_title"))
    if not norm_title:
        norm_title = "unknown_title"
    issn = extract_canonical_issn(row)
    year = safe_clean(row.get("academic_year") or row.get("year")) or "unknown_year"
    if issn:
        return f"j:{norm_title}|{issn}|{year}"
    return f"j:{norm_title}|{year}"


def get_patent_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "file_no:none"
    file_no = extract_canonical_file_no(row)
    if file_no:
        return f"file_no:{file_no}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("patent_title")) or "unknown_title"
    year = safe_clean(row.get("academic_year") or row.get("year")) or "unknown_year"
    return f"title:{norm_title}|{year}"


def get_book_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "unknown_title|no_isbn|unknown_year"
    doi = extract_canonical_doi(row)
    if doi:
        return f"doi:{doi}"
    isbn = extract_canonical_isbn(row)
    if isbn:
        return f"isbn:{isbn}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("book") or row.get("book_title")) or "unknown_title"
    year = safe_clean(row.get("academic_year") or row.get("year")) or "unknown_year"
    return f"b:{norm_title}|{year}"


def get_ipr_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "unknown_title|unknown_year"
    file_no = extract_canonical_file_no(row)
    if file_no:
        return f"file_no:{file_no}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("details")) or "unknown_title"
    year = safe_clean(row.get("academic_year") or row.get("year")) or "unknown_year"
    return f"ipr:{norm_title}|{year}"


def get_project_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "sanction:none"
    file_no = extract_canonical_file_no(row)
    if file_no:
        return f"sanction:{file_no}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("project_title")) or "unknown_title"
    agency = normalize_title_for_matching(row.get("agency") or row.get("funding_agency"))
    return f"proj:{norm_title}|{agency}" if agency else f"proj:{norm_title}"


def get_conference_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "conf:unknown"
    doi = extract_canonical_doi(row)
    if doi:
        return f"doi:{doi}"
    norm_title = normalize_title_for_matching(row.get("title") or row.get("paper_title")) or "unknown_title"
    year = safe_clean(row.get("academic_year") or row.get("year")) or "unknown_year"
    return f"conf:{norm_title}|{year}"


def get_document_dedupe_key(row: Dict[str, Any]) -> str:
    if not row:
        return "file:unknown|0"
    file_hash = safe_clean(row.get("file_hash") or row.get("hash"))
    if file_hash and file_hash not in _NULL_STRINGS:
        return f"hash:{file_hash}"
    doc_key = safe_clean(row.get("doc_key") or row.get("document_key"))
    if doc_key and doc_key not in _NULL_STRINGS:
        return f"dockey:{doc_key}"
    filename = safe_clean(row.get("original_filename") or row.get("filename") or row.get("title")) or "unknown"
    size = str(row.get("file_size") or row.get("size") or "0")
    return f"file:{filename}|{size}"


def normalize_patent_status(status_str: Optional[str]) -> str:
    if not status_str:
        return "Pending"
    s_lower = str(status_str).strip().lower()
    if "grant" in s_lower:
        return "Granted"
    if any(w in s_lower for w in ("file", "submit", "process", "pend", "publish")):
        return "Pending"
    return "Pending"


def sort_key_representative(r: Dict[str, Any]):
    """Prefer richest/highest-quality canonical row: DOI/ISBN > fuller venue > higher score > newest timestamp."""
    has_doi = 1 if extract_canonical_doi(r) else 0
    has_id = 1 if (extract_canonical_isbn(r) or extract_canonical_issn(r) or extract_canonical_file_no(r)) else 0
    venue_len = len(_extract_row_venue(r))
    title_len = len(_extract_row_title(r))
    score = float(r.get("final_validated_score") or r.get("score") or 0.0)
    upd = str(r.get("updated_at") or "")
    cre = str(r.get("created_at") or "")
    try:
        row_id = int(r.get("id") or 0)
    except Exception:
        row_id = 0
    return (has_doi, has_id, venue_len, title_len, score, upd, cre, row_id)


# ---------------------------------------------------------------------------
# Union-Find Fuzzy Cross-Faculty Clusterer
# ---------------------------------------------------------------------------

class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if ra < rb:
            self.parent[rb] = ra
        else:
            self.parent[ra] = rb
        return True


def _extract_meta(row: Dict[str, Any], key_fn, verified_dois: Optional[Dict[str, str]]) -> Dict[str, Any]:
    raw_title = _extract_row_title(row)
    norm_title = normalize_title_for_matching(raw_title)
    doi = extract_canonical_doi(row)
    if not doi and verified_dois and norm_title in verified_dois:
        doi = verified_dois[norm_title]
    return {
        "base_key": key_fn(row),
        "norm_title": norm_title,
        "tokens": _title_tokens(norm_title),
        "doi": doi,
        "isbn": extract_canonical_isbn(row),
        "issn": extract_canonical_issn(row),
        "file_no": extract_canonical_file_no(row),
        "venue": _extract_row_venue(row),
        "year": safe_clean(row.get("academic_year") or row.get("year")),
    }


def _have_conflicting_hard_ids(ma: Dict[str, Any], mb: Dict[str, Any]) -> bool:
    if ma["doi"] and mb["doi"] and ma["doi"] != mb["doi"]:
        return True
    if ma["isbn"] and mb["isbn"] and ma["isbn"] != mb["isbn"]:
        return True
    if ma["file_no"] and mb["file_no"] and ma["file_no"] != mb["file_no"]:
        return True
    if (
        ma["issn"]
        and mb["issn"]
        and ma["issn"] != mb["issn"]
        and _venue_overlap(ma["venue"], mb["venue"]) < 0.4
    ):
        return True
    return False


def group_records_by_key(
    rows: List[Dict[str, Any]],
    key_fn,
    category_name: str = "publication",
    *,
    verified_dois: Optional[Dict[str, str]] = None,
    enable_fuzzy: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Groups raw filtered records using 3-layer Co-Authored Entity Resolution:
      1. Exact canonical identifier match (DOI / ISBN / File No / base_key)
      2. Exact normalized title match (ignoring punctuation, casing, missing DOI on one copy)
      3. High-confidence fuzzy title clustering (Union-Find with token-overlap blocking)

    Returns:
      1. List of canonical grouped items (with `contributors[]`, `faculty_count`, `record_count`,
         `dedupe_key`, `match_reason`, `is_co_authored`, `is_duplicate_group`, representative fields).
      2. Summary metrics dictionary (raw vs distinct outputs vs distinct faculty credits).
    """
    n = len(rows)
    if n == 0:
        cat_prefix = category_name.rstrip("s")
        return [], {
            f"total_{cat_prefix}_submissions_raw": 0,
            f"total_distinct_{cat_prefix}s": 0,
            f"total_distinct_faculty_{cat_prefix}_credits": 0,
            f"duplicate_{cat_prefix}_groups": 0,
            f"duplicate_{cat_prefix}_rows": 0,
            "co_authored_groups_count": 0,
            "raw_filtered_count": 0,
            "grouped_filtered_count": 0,
            "duplicate_groups_count": 0,
            "duplicate_rows_removed": 0,
        }

    metas = [_extract_meta(r, key_fn, verified_dois) for r in rows]
    uf = _UnionFind(n)
    merge_reasons: Dict[int, str] = {}

    def _merge(i: int, j: int, reason: str) -> None:
        if uf.union(i, j):
            root = uf.find(i)
            merge_reasons.setdefault(root, reason)

    # Pass 1: Fast O(N) exact hash merges (base_key, DOI, ISBN, File No, exact normalized title)
    by_base_key: Dict[str, int] = {}
    by_doi: Dict[str, int] = {}
    by_isbn: Dict[str, int] = {}
    by_file_no: Dict[str, int] = {}
    by_norm_title: Dict[str, List[int]] = {}

    for idx, m in enumerate(metas):
        bk = m["base_key"]
        if bk in by_base_key:
            _merge(by_base_key[bk], idx, "Exact Canonical Key")
        else:
            by_base_key[bk] = idx

        if m["doi"]:
            if m["doi"] in by_doi:
                _merge(by_doi[m["doi"]], idx, "Exact DOI")
            else:
                by_doi[m["doi"]] = idx

        if m["isbn"]:
            if m["isbn"] in by_isbn:
                _merge(by_isbn[m["isbn"]], idx, "Normalized ISBN")
            else:
                by_isbn[m["isbn"]] = idx

        if m["file_no"]:
            if m["file_no"] in by_file_no:
                _merge(by_file_no[m["file_no"]], idx, "Normalized File/Sanction No")
            else:
                by_file_no[m["file_no"]] = idx

        nt = m["norm_title"]
        if len(nt) >= 10:
            prev_list = by_norm_title.setdefault(nt, [])
            for prev_idx in prev_list:
                pm = metas[prev_idx]
                if not _have_conflicting_hard_ids(pm, m) and _years_compatible(pm["year"], m["year"]):
                    _merge(prev_idx, idx, "Normalized Title")
                    break
            prev_list.append(idx)

    # Pass 2: Token-indexed Fuzzy Title Clustering (fast even on 10k rows; skips documents category)
    if enable_fuzzy and category_name not in ("document", "documents"):
        token_index: Dict[str, List[int]] = {}
        for idx, m in enumerate(metas):
            if len(m["norm_title"]) < 18 or len(m["tokens"]) < 3:
                continue
            for tok in m["tokens"]:
                if len(tok) >= 4:
                    token_index.setdefault(tok, []).append(idx)

        seen_pairs: Set[Tuple[int, int]] = set()
        for idx, m in enumerate(metas):
            if len(m["norm_title"]) < 18 or len(m["tokens"]) < 3:
                continue
            candidate_counts: Dict[int, int] = {}
            for tok in m["tokens"]:
                if len(tok) < 4:
                    continue
                postings = token_index.get(tok) or []
                if len(postings) > 80:
                    continue  # Ignore overly common academic words
                for cand_idx in postings:
                    if cand_idx > idx:
                        candidate_counts[cand_idx] = candidate_counts.get(cand_idx, 0) + 1

            for cand_idx, shared in candidate_counts.items():
                if shared < 2:
                    continue
                if uf.find(idx) == uf.find(cand_idx):
                    continue
                pair = (idx, cand_idx)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)

                cm = metas[cand_idx]
                if _have_conflicting_hard_ids(m, cm):
                    continue
                if not _years_compatible(m["year"], cm["year"]):
                    continue

                sim = title_similarity_score(m["norm_title"], cm["norm_title"])
                same_context = bool(
                    (m["issn"] and cm["issn"] and m["issn"] == cm["issn"])
                    or (_venue_overlap(m["venue"], cm["venue"]) >= 0.5)
                )
                threshold = 0.80 if same_context else 0.86
                if sim >= threshold:
                    _merge(idx, cand_idx, f"Fuzzy Title Match ({int(round(sim * 100))}%)")

    # Collect final clusters
    clusters: Dict[int, List[int]] = {}
    for idx in range(n):
        clusters.setdefault(uf.find(idx), []).append(idx)

    raw_filtered_count = n
    grouped_filtered_count = len(clusters)
    faculty_credits_set: Set[Tuple[str, str]] = set()
    grouped_items: List[Dict[str, Any]] = []
    duplicate_groups_count = 0
    co_authored_groups_count = 0

    for root, member_indices in clusters.items():
        group_rows = [rows[i] for i in member_indices]
        group_metas = [metas[i] for i in member_indices]

        # Derive stable canonical dedupe_key for this cluster
        cluster_doi = next((m["doi"] for m in group_metas if m["doi"]), "")
        cluster_isbn = next((m["isbn"] for m in group_metas if m["isbn"]), "")
        cluster_file_no = next((m["file_no"] for m in group_metas if m["file_no"]), "")
        sorted_group_rows = sorted(group_rows, key=sort_key_representative, reverse=True)
        representative = sorted_group_rows[0]

        if cluster_doi:
            canonical_key = f"doi:{cluster_doi}"
        elif cluster_isbn:
            canonical_key = f"isbn:{cluster_isbn}"
        elif cluster_file_no:
            canonical_key = f"file_no:{cluster_file_no}"
        else:
            canonical_key = key_fn(representative)

        # Unique contributors & individual faculty credits
        contrib_map: Dict[str, Dict[str, Any]] = {}
        for r in group_rows:
            fe = safe_clean(r.get("faculty_email") or r.get("email"))
            if fe:
                faculty_credits_set.add((fe, canonical_key))
                if fe not in contrib_map:
                    contrib_map[fe] = {
                        "faculty_name": r.get("faculty_name") or r.get("full_name") or fe,
                        "faculty_email": fe,
                        "department": r.get("department") or "",
                        "school": r.get("school") or "",
                        "designation": r.get("designation") or "",
                    }
        contributors = list(contrib_map.values())
        fac_count = len(contributors)
        rec_count = len(group_rows)
        is_dup = (rec_count > 1 or fac_count > 1)
        is_co = fac_count > 1
        if is_dup:
            duplicate_groups_count += 1
        if is_co:
            co_authored_groups_count += 1

        grouped_dict = dict(representative)
        grouped_dict["dedupe_key"] = canonical_key
        grouped_dict["canonical_doi"] = cluster_doi or None
        grouped_dict["match_reason"] = merge_reasons.get(root, "Unique Record") if is_dup else "Unique Record"
        grouped_dict["title"] = (
            representative.get("title")
            or representative.get("paper_title")
            or representative.get("book")
            or representative.get("patent_title")
            or ""
        )
        grouped_dict["academic_year"] = representative.get("academic_year") or ""
        grouped_dict["record_count"] = rec_count
        grouped_dict["faculty_count"] = fac_count
        grouped_dict["contributors"] = contributors
        grouped_dict["is_co_authored"] = is_co
        grouped_dict["is_duplicate_group"] = is_dup

        if category_name in ("patent", "patents"):
            grouped_dict["patent_title"] = representative.get("patent_title") or representative.get("title") or ""
            grouped_dict["file_number"] = representative.get("file_number") or representative.get("file_no") or representative.get("patent_number") or ""
            grouped_dict["status"] = normalize_patent_status(representative.get("patent_status") or representative.get("status"))

        if category_name in ("project", "projects", "proposal", "proposals"):
            # Use max reported sanctioned/proposed amount in the joint project cluster (never sum across Co-PIs!)
            amounts = [float(r.get("amount") or r.get("funding_amount") or 0.0) for r in group_rows]
            grouped_dict["amount"] = max(amounts) if amounts else 0.0
            grouped_dict["is_external"] = any(bool(r.get("is_external")) for r in group_rows)

        scores = [float(r.get("final_validated_score") or r.get("score") or 0.0) for r in group_rows]
        grouped_dict["final_validated_score"] = max(scores) if scores else 0.0

        grouped_items.append(grouped_dict)

    total_distinct_faculty_credits = len(faculty_credits_set)
    duplicate_rows_removed = raw_filtered_count - grouped_filtered_count

    cat_prefix = category_name.rstrip("s")
    metrics_summary = {
        f"total_{cat_prefix}_submissions_raw": raw_filtered_count,
        f"total_distinct_{cat_prefix}s": grouped_filtered_count,
        f"total_distinct_faculty_{cat_prefix}_credits": total_distinct_faculty_credits,
        f"duplicate_{cat_prefix}_groups": duplicate_groups_count,
        f"duplicate_{cat_prefix}_rows": duplicate_rows_removed,
        "co_authored_groups_count": co_authored_groups_count,
        "raw_filtered_count": raw_filtered_count,
        "grouped_filtered_count": grouped_filtered_count,
        "duplicate_groups_count": duplicate_groups_count,
        "duplicate_rows_removed": duplicate_rows_removed,
    }

    return grouped_items, metrics_summary
