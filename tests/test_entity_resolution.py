"""
Comprehensive unit & integration tests for Canonical Entity Resolution & Taxonomy Normalization.
Ensures dirty free-text variations ('q1', 'Q1', 'quarter1', 'quarter 1', 'Scopus, Q1',
'springer', 'DYPIU Seed Money', 'FER Genrated', 'INPRCOESS', 'COPI', etc.) collapse cleanly
into canonical categories across Analytics charts and filters.
"""
from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Boolean, create_engine
from sqlalchemy.orm import sessionmaker

from app.repositories.books_analytics_repository import BooksAnalyticsRepository
from app.repositories.journals_analytics_repository import JournalsAnalyticsRepository
from app.repositories.projects_funding_analytics_repository import ProjectsFundingAnalyticsRepository
from app.utils.entity_resolution import (
    build_fuzzy_entity_map,
    is_indexed_journal,
    normalize_conference_type,
    normalize_event_level,
    normalize_funding_agency,
    normalize_ict_quadrant,
    normalize_journal_indexing,
    normalize_patent_scope,
    normalize_patent_status,
    normalize_project_role,
    normalize_project_status,
    normalize_publisher,
)


def test_journal_indexing_quartile_resolution():
    for variant in (
        "q1",
        "Q1",
        "quarter1",
        "quarter 1",
        "Quartile 1",
        "Q-1",
        "1st quartile",
        "Scopus, Q1",
        "Science Citation Index Expanded (SCIE) Q1",
        "(Q1,IF-3.9)SCIE,Scopus",
        "WoS, Scopus, (I.F 4.3, Q1)",
    ):
        assert normalize_journal_indexing(variant) == "Q1", f"Failed for {variant!r}"

    for variant in ("q2", "Q2", "quarter 2", "Q2-Scopus", "Q2 ESCI", "SCIE (Q2) IF- 1.3", "SCOPUS Q2-  In process"):
        assert normalize_journal_indexing(variant) == "Q2", f"Failed for {variant!r}"

    for variant in ("q3", "Q3", "quarter3", "Q3 Scopus", "Indexed in Scopus- Q3 Category"):
        assert normalize_journal_indexing(variant) == "Q3", f"Failed for {variant!r}"

    for variant in ("q4", "Q4", "quarter 4", "SCIE (Q4) IF- 0.10"):
        assert normalize_journal_indexing(variant) == "Q4", f"Failed for {variant!r}"

    for variant in ("SCI", "SCIE, SCOPUS", "SCOPUS/SCI/ SCIE/WoS", "Web of Science", "WoS, Scopus"):
        assert normalize_journal_indexing(variant) == "SCI", f"Failed for {variant!r}"

    for variant in ("scopus", "Scopus", "SCOPUS", "SCOPUS in process"):
        assert normalize_journal_indexing(variant) == "SCOPUS", f"Failed for {variant!r}"

    assert normalize_journal_indexing("ESCI") == "ESCI"
    assert normalize_journal_indexing("UGC") == "UGC-CARE"
    assert normalize_journal_indexing("UGC-CARE") == "UGC-CARE"
    assert normalize_journal_indexing("ABDC- 'C' Category") == "ABDC"
    assert normalize_journal_indexing("in process") == "Under Process"
    assert normalize_journal_indexing("Under Process") == "Under Process"
    assert normalize_journal_indexing("NA") == "Unindexed / Missing"
    assert normalize_journal_indexing("-") == "Unindexed / Missing"
    assert is_indexed_journal("quarter 1") is True
    assert is_indexed_journal("NA") is False
    assert is_indexed_journal("Under Process") is False


def test_publisher_and_agency_entity_resolution():
    for v in ("springer", "Springer", "Springer Nature", "International (Springer Nature Singapore)", "Lecture Notes in Networks and Systems"):
        assert normalize_publisher(v) == "Springer", f"Failed for {v!r}"

    for v in ("Taylor & Francis", "Taylor n Francis", "Taylor and Francis, CRC press", "Taylor & Francis Group"):
        assert normalize_publisher(v) == "Taylor & Francis / CRC Press", f"Failed for {v!r}"

    for v in ("Elsevier", "International (Elsevier)"):
        assert normalize_publisher(v) == "Elsevier"

    for v in ("International", "iNTERNATIONAL", "Inter-National", "International Publication", "International Publisher"):
        assert normalize_publisher(v) == "International Publisher (General)", f"Failed for {v!r}"

    for v in (
        "DYPIU",
        "DYPIU, Akurdi",
        "DYPIU Seed Money",
        "DYPIU seed grant",
        "Seed money, DYPIU",
        "Intramural-DYPIU",
        "D Y PATIL INTERNATIONAL UNIVERISTY",
        "R & D Cell,DYPIU",
        "CISR, D Y Patil International University, Pune",
    ):
        assert normalize_funding_agency(v) == "DYPIU (Internal / Seed Grant)", f"Failed for {v!r}"

    assert normalize_funding_agency("ANRF") == "ANRF (Govt. of India)"
    assert normalize_funding_agency("Anusandhan National Research Foundation (ANRF) Govt of India") == "ANRF (Govt. of India)"
    assert normalize_funding_agency("Department of Science & Technology (DST)") == "DST (Govt. of India)"
    assert normalize_funding_agency("Science and Engineering Research Board") == "DST-SERB"

    # Fuzzy residual typo clustering
    fmap = build_fuzzy_entity_map(["Gtech Enterprises", "Gtech Enterprises", "Gtech Enterprizes"])
    assert fmap["Gtech Enterprizes"] == "Gtech Enterprises"


def test_patents_projects_conferences_and_ict_resolution():
    assert normalize_patent_status("Filled") == "Filed"
    assert normalize_patent_status("Design eFilling Done") == "Filed"
    assert normalize_patent_status("FER Genrated") == "Published"
    assert normalize_patent_status("FER GGenrated") == "Published"
    assert normalize_patent_status("Registered") == "Granted"
    assert normalize_patent_status("Submitted, will be published in June") == "Pending"
    assert normalize_patent_scope("", fallback_type="UK Design") == "International"
    assert normalize_patent_scope("", fallback_type="National Utility Patent") == "Domestic"

    assert normalize_project_status("INPRCOESS") == "Ongoing"
    assert normalize_project_status("on going no funding") == "Ongoing"
    assert normalize_project_status("Running") == "Ongoing"
    assert normalize_project_status("Grant Received") == "Sanctioned"
    assert normalize_project_role("COPI") == "Co-Principal Investigator"
    assert normalize_project_role("Co PI") == "Co-Principal Investigator"
    assert normalize_project_role("Supervisior") == "Mentor / Supervisor"

    assert normalize_event_level("Interenational") == "International"
    assert normalize_event_level("State Level") == "State"
    assert normalize_event_level("University Level") == "University / Institutional"
    assert normalize_conference_type("FDP Organised") == "FDP / STTP"
    assert normalize_conference_type("Coference Proceeding") == "Paper Presentation / Publication"
    assert normalize_ict_quadrant("II - Reading materials/PDFs") == "Quadrant II (e-Content)"
    assert normalize_ict_quadrant("Quadrant IV") == "Quadrant IV (Self-Assessment)"


def test_repositories_collapse_dirty_categories_end_to_end():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    meta = MetaData()

    fp = Table(
        "faculty_profiles", meta,
        Column("id", Integer, primary_key=True),
        Column("email", String), Column("full_name", String), Column("employee_id", String),
        Column("department", String), Column("school", String), Column("designation", String),
        Column("is_active", Boolean),
    )
    jp = Table(
        "journal_publications", meta,
        Column("id", Integer, primary_key=True),
        Column("faculty_email", String), Column("title", String), Column("journal", String),
        Column("issn", String), Column("indexing", String), Column("academic_year", String),
        Column("score", Float), Column("hod_score", Float), Column("director_score", Float),
        Column("dean_score", Float), Column("vc_score", Float),
    )
    bp = Table(
        "book_publications", meta,
        Column("id", Integer, primary_key=True),
        Column("faculty_email", String), Column("title", String), Column("book", String),
        Column("isbn", String), Column("publisher", String), Column("first_author", String),
        Column("academic_year", String), Column("score", Float), Column("vc_score", Float),
    )
    rp = Table(
        "research_projects", meta,
        Column("id", Integer, primary_key=True),
        Column("faculty_email", String), Column("title", String), Column("agency", String),
        Column("sanction_date", String), Column("amount", Float), Column("role", String),
        Column("project_status", String), Column("academic_year", String),
        Column("score", Float), Column("hod_score", Float), Column("director_score", Float),
        Column("dean_score", Float), Column("vc_score", Float),
    )
    meta.create_all(engine)

    with engine.begin() as conn:
        conn.execute(fp.insert(), [{
            "id": 1, "email": "dr.test@dypiu.ac.in", "full_name": "Dr. Test", "employee_id": "E1",
            "department": "CS", "school": "SoCSEA", "designation": "Professor", "is_active": True,
        }])
        # 5 dirty Q1 variants MUST collapse into 1 canonical category 'Q1'
        conn.execute(jp.insert(), [
            {"id": 1, "faculty_email": "dr.test@dypiu.ac.in", "title": "Paper 1", "journal": "IEEE Access", "issn": "1", "indexing": "q1", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
            {"id": 2, "faculty_email": "dr.test@dypiu.ac.in", "title": "Paper 2", "journal": "IEEE Access", "issn": "2", "indexing": "Q1", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
            {"id": 3, "faculty_email": "dr.test@dypiu.ac.in", "title": "Paper 3", "journal": "IEEE Access", "issn": "3", "indexing": "quarter 1", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
            {"id": 4, "faculty_email": "dr.test@dypiu.ac.in", "title": "Paper 4", "journal": "Nature", "issn": "4", "indexing": "(Q1,IF-3.9)SCIE,Scopus", "academic_year": "2026-2027", "score": 12.0, "vc_score": 12.0},
            {"id": 5, "faculty_email": "dr.test@dypiu.ac.in", "title": "Paper 5", "journal": "Scopus J", "issn": "5", "indexing": "scopus", "academic_year": "2026-2027", "score": 8.0, "vc_score": 8.0},
        ])
        # 3 dirty Springer variants MUST collapse into 1 publisher 'Springer'
        conn.execute(bp.insert(), [
            {"id": 1, "faculty_email": "dr.test@dypiu.ac.in", "title": "Book 1", "book": "B1", "isbn": "978-1", "publisher": "springer", "first_author": "Yes", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
            {"id": 2, "faculty_email": "dr.test@dypiu.ac.in", "title": "Book 2", "book": "B2", "isbn": "978-2", "publisher": "Springer Nature", "first_author": "Yes", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
            {"id": 3, "faculty_email": "dr.test@dypiu.ac.in", "title": "Book 3", "book": "B3", "isbn": "978-3", "publisher": "International (Springer Nature Singapore)", "first_author": "No", "academic_year": "2026-2027", "score": 10.0, "vc_score": 10.0},
        ])
        # 3 dirty DYPIU agency variants MUST collapse into 1 canonical agency
        conn.execute(rp.insert(), [
            {"id": 1, "faculty_email": "dr.test@dypiu.ac.in", "title": "Proj 1", "agency": "DYPIU", "amount": 50000.0, "role": "PI", "project_status": "INPRCOESS", "academic_year": "2026-2027"},
            {"id": 2, "faculty_email": "dr.test@dypiu.ac.in", "title": "Proj 2", "agency": "DYPIU Seed Money", "amount": 75000.0, "role": "COPI", "project_status": "on going no funding", "academic_year": "2026-2027"},
            {"id": 3, "faculty_email": "dr.test@dypiu.ac.in", "title": "Proj 3", "agency": "R & D Cell,DYPIU", "amount": 25000.0, "role": "PI", "project_status": "Running", "academic_year": "2026-2027"},
        ])

    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        j_repo = JournalsAnalyticsRepository(db)
        qual = j_repo.quality_indexing({})
        dist = {item["indexing"]: item["count"] for item in qual["indexing_category_distribution"]}
        assert dist == {"Q1": 4, "SCOPUS": 1}, f"Unexpected journal indexing dist: {dist}"
        # Filtering by canonical 'Q1' catches ALL 4 messy variants!
        q1_filtered = j_repo.records(1, 50, {"indexing": "quarter 1"})
        assert q1_filtered["total"] == 4

        b_repo = BooksAnalyticsRepository(db)
        pubs = b_repo.publishers({})
        assert len(pubs) == 1
        assert pubs[0]["publisher"] == "Springer"
        assert pubs[0]["total_books"] == 3
        b_ov = b_repo.overview({})
        assert b_ov["first_author_contributions"] == 2
        assert b_ov["coauthored_contributions"] == 1

        p_repo = ProjectsFundingAnalyticsRepository(db)
        agencies = p_repo.funding_agencies({})
        assert len(agencies) == 1
        assert agencies[0]["agency"] == "DYPIU (Internal / Seed Grant)"
        assert agencies[0]["funded_project_count"] == 3
        assert agencies[0]["total_sanctioned_amount"] == 150000.0
    finally:
        db.close()
        engine.dispose()


def test_designation_department_amount_and_effective_grand_max():
    import json
    from app.repositories.custom_analytics_repository import CustomAnalyticsRepository
    from app.repositories.hr_analytics_repository import HrAnalyticsRepository
    from app.schemas.custom_analytics import CustomChartSpec
    from app.utils.entity_resolution import format_department_label, normalize_designation, parse_safe_amount

    assert normalize_designation("Assistant professor") == "Assistant Professor"
    assert normalize_designation("Assistant Professor in SoCSEA") == "Assistant Professor"
    assert normalize_designation("Sr. Assistant Professor") == "Senior Assistant Professor"
    assert normalize_designation("Associate Professor, hod (Chemical Dept)") == "Associate Professor"
    assert normalize_designation("Professor , Director") == "Professor"
    assert normalize_designation(None) == "Not Specified"

    assert format_department_label(None, "SoCSEA") == "SoCSEA (School-level)"
    assert format_department_label("Mechanical Engineering", "SoEMR") == "Mechanical Engineering"

    assert parse_safe_amount("₹1,50,000") == 150000.0
    assert parse_safe_amount("000") == 0.0
    assert parse_safe_amount("NA") == 0.0

    # Verify HR Analytics uses effectiveGrandMax (no 370->575 cliff!) & Custom Dashboard snapshot fallback
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    meta = MetaData()
    fp = Table(
        "faculty_profiles", meta,
        Column("id", Integer, primary_key=True), Column("email", String), Column("full_name", String),
        Column("employee_id", String), Column("department", String), Column("school", String),
        Column("designation", String), Column("appraisal_role", String), Column("is_active", Boolean),
    )
    decls = Table(
        "declarations", meta,
        Column("id", Integer, primary_key=True), Column("faculty_email", String),
        Column("academic_year", String), Column("grand_total", Float), Column("status", String),
        Column("part_d_status", String),
    )
    snaps = Table(
        "appraisal_snapshots", meta,
        Column("id", Integer, primary_key=True), Column("faculty_email", String),
        Column("academic_year", String), Column("payload", String),
    )
    meta.create_all(engine)

    with engine.begin() as conn:
        conn.execute(fp.insert(), [
            {"id": 1, "email": "a@dypiu.ac.in", "full_name": "Prof A", "employee_id": "1", "department": None, "school": "SoCSEA", "designation": "Assistant professor", "appraisal_role": "faculty", "is_active": True},
            {"id": 2, "email": "b@dypiu.ac.in", "full_name": "Prof B", "employee_id": "2", "department": None, "school": "SoCSEA", "designation": "Professor, hod", "appraisal_role": "faculty", "is_active": True},
        ])
        conn.execute(decls.insert(), [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "academic_year": "2025-2026", "grand_total": 365.0, "status": "Reviewed", "part_d_status": "pending"},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "academic_year": "2025-2026", "grand_total": 375.0, "status": "Reviewed", "part_d_status": "pending"},
        ])
        snap_payload_a = json.dumps({
            "totals": {"grandTotal": 365, "effectiveGrandMax": 550},
            "form": {
                "journals": [{"title": "Real Paper", "indexing": "Q1"}, {"title": "", "indexing": ""}],
                "patents": [{"title": "NA"}, {"title": "Smart Sensor Patent"}],
            },
        })
        snap_payload_b = json.dumps({"totals": {"grandTotal": 375, "effectiveGrandMax": 550}, "form": {}})
        conn.execute(snaps.insert(), [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "academic_year": "2025-2026", "payload": snap_payload_a},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "academic_year": "2025-2026", "payload": snap_payload_b},
        ])

    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        hr = HrAnalyticsRepository(db)
        rep = hr.get_executive_report({"academic_year": "2025-2026"})
        rows_by_em = {r["email"]: r for r in rep["teaching_scoreboard"]}
        # Higher score MUST produce strictly higher final_pct (no 370->575 cliff!)
        assert rows_by_em["a@dypiu.ac.in"]["self_max"] == 550.0
        assert rows_by_em["b@dypiu.ac.in"]["self_max"] == 550.0
        assert rows_by_em["b@dypiu.ac.in"]["final_pct"] > rows_by_em["a@dypiu.ac.in"]["final_pct"]
        assert rows_by_em["a@dypiu.ac.in"]["department"] == "SoCSEA (School-level)"
        assert rows_by_em["a@dypiu.ac.in"]["designation"] == "Assistant Professor"

        # Custom Dashboard research_outputs falls back to appraisal_snapshots & filters out blank/NA rows!
        cust = CustomAnalyticsRepository(db)
        out = cust.execute_spec(
            CustomChartSpec(dataset="research_outputs", chart_type="bar", group_by="category", metric="total_outputs"),
            {"scope": "all", "allowed_schools": None},
        )
        pts = {p["label"]: p["value"] for p in out["series"]}
        assert pts == {"Journals": 1.0, "Patents": 1.0}, f"Unexpected snapshot fallback pts: {pts}"
    finally:
        db.close()
        engine.dispose()


def test_faculty_research_category_records_normalizes_for_frontend_charts():
    """Verify /api/v1/analytics/research/publications returns canonical indexing so frontend DonutChart collapses Scopus/scopus/SCOPUS/Q1."""
    from collections import Counter
    from app.repositories.faculty_research_analytics_repository import FacultyResearchAnalyticsRepository

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    meta = MetaData()
    fp = Table(
        "faculty_profiles", meta,
        Column("id", Integer, primary_key=True), Column("email", String), Column("full_name", String),
        Column("employee_id", String), Column("department", String), Column("school", String),
        Column("designation", String), Column("is_active", Boolean),
    )
    jp = Table(
        "journal_publications", meta,
        Column("id", Integer, primary_key=True), Column("faculty_email", String), Column("title", String),
        Column("journal", String), Column("issn", String), Column("indexing", String),
        Column("academic_year", String), Column("score", Float), Column("vc_score", Float),
    )
    meta.create_all(engine)

    with engine.begin() as conn:
        conn.execute(fp.insert(), [{
            "id": 1, "email": "dr.pub@dypiu.ac.in", "full_name": "Dr. Pub", "employee_id": "E9",
            "department": "CS", "school": "SoCSEA", "designation": "Assistant professor", "is_active": True,
        }])
        conn.execute(jp.insert(), [
            {"id": 1, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T1", "journal": "J1", "issn": "1", "indexing": "Scopus", "academic_year": "2025-2026", "score": 10, "vc_score": 10},
            {"id": 2, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T2", "journal": "J2", "issn": "2", "indexing": "scopus", "academic_year": "2025-2026", "score": 10, "vc_score": 10},
            {"id": 3, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T3", "journal": "J3", "issn": "3", "indexing": "SCOPUS", "academic_year": "2025-2026", "score": 10, "vc_score": 10},
            {"id": 4, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T4", "journal": "J4", "issn": "4", "indexing": "Scopus Indexed", "academic_year": "2025-2026", "score": 10, "vc_score": 10},
            {"id": 5, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T5", "journal": "J5", "issn": "5", "indexing": "quarter 1", "academic_year": "2025-2026", "score": 12, "vc_score": 12},
            {"id": 6, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T6", "journal": "J6", "issn": "6", "indexing": "UGC Care", "academic_year": "2025-2026", "score": 8, "vc_score": 8},
            {"id": 7, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T7", "journal": "J7", "issn": "7", "indexing": "UGC care", "academic_year": "2025-2026", "score": 8, "vc_score": 8},
            {"id": 8, "faculty_email": "dr.pub@dypiu.ac.in", "title": "T8", "journal": "J8", "issn": "8", "indexing": "NA", "academic_year": "2025-2026", "score": 0, "vc_score": 0},
        ])

    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        repo = FacultyResearchAnalyticsRepository(db)
        res = repo.category_records("journal_publications", {}, page=1, page_size=50)
        ctr = Counter(item["indexing"] for item in res["items"])
        assert ctr == {"SCOPUS": 4, "Q1": 1, "UGC-CARE": 2, "Unindexed / Missing": 1}, f"Got {ctr}"
        # Canonical filtering on category_records works for dirty inputs too!
        res_scopus = repo.category_records("journal_publications", {"indexing": "scopus"}, page=1, page_size=50)
        assert res_scopus["total"] == 4
    finally:
        db.close()
        engine.dispose()
