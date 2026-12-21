"""
Comprehensive unit & integration tests for 3-Layer Co-Authored Research Deduplication
& Fuzzy Cross-Faculty Entity Resolution.

Covers:
  1. Layer 1: Canonical DOI (`https://doi.org/...` vs bare DOI vs missing DOI), ISBN-10/13,
     Patent/Grant File No normalization (`IN 2026/2100-4567` vs `IN202621004567`).
  2. Layer 2: Exact normalized title matching (casing, punctuation, unicode dashes, year tags `(2026)`).
  3. Layer 3: High-confidence Union-Find fuzzy title clustering (typos, hyphen/subtitle differences,
     abbreviated journal names like `IEEE Trans.` vs `IEEE Transactions on...`).
  4. Anti-False-Positive Safety Brakes:
     - Different non-empty DOIs (`Part I` vs `Part II`) NEVER merge.
     - Different non-empty ISBNs or File Nos NEVER merge.
     - Different ISSNs in unrelated journals NEVER merge.
     - Short generic titles (`"AI Project"`, `"ML Study"`) NEVER false-merge.
  5. Cross-Table `research_verifications` DOI linkage (`load_verified_doi_map`).
  6. Joint Grant Funding Deduplication in `ProjectsFundingAnalyticsService` AND
     `CustomAnalyticsRepository` (`research_outputs`):
     - PI + Co-PI entering the same ₹5,00,000 DST project counts as 1 project,
       ₹5,00,000 institutional funding, AND 2 faculty receiving funding (Zero Individual Penalty).
"""

import unittest

from sqlalchemy import Boolean, Column, Float, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import sessionmaker

from app.repositories.custom_analytics_repository import CustomAnalyticsRepository
from app.schemas.custom_analytics import CustomChartSpec
from app.services.projects_funding_analytics_service import ProjectsFundingAnalyticsService
from app.utils.deduplication import (
    extract_canonical_doi,
    extract_canonical_file_no,
    extract_canonical_isbn,
    get_book_dedupe_key,
    get_conference_dedupe_key,
    get_journal_dedupe_key,
    get_patent_dedupe_key,
    get_project_dedupe_key,
    group_records_by_key,
    load_verified_doi_map,
    normalize_title_for_matching,
)


class TestCoAuthoredDeduplicationEngine(unittest.TestCase):
    def test_layer1_canonical_identifiers_merge_coauthors(self):
        rows = [
            {
                "id": 1,
                "faculty_email": "alice@dypiu.ac.in",
                "faculty_name": "Dr. Alice",
                "department": "CSE",
                "title": "Deep Residual Learning for Image Recognition",
                "journal": "IEEE Transactions on Pattern Analysis",
                "issn": "https://doi.org/10.1109/CVPR.2016.90",
                "academic_year": "2025-26",
                "score": 15.0,
            },
            {
                "id": 2,
                "faculty_email": "bob@dypiu.ac.in",
                "faculty_name": "Dr. Bob",
                "department": "AI",
                "title": "Deep residual learning for image recognition (2025).",
                "journal": "IEEE Trans. Pattern Analysis",
                "issn": "10.1109/cvpr.2016.90",
                "academic_year": "2025-26",
                "score": 12.0,
            },
            {
                "id": 3,
                "faculty_email": "carol@dypiu.ac.in",
                "faculty_name": "Dr. Carol",
                "department": "CSE",
                "title": "Deep Residual Learning for Image Recognition!",
                "journal": "IEEE TPAMI",
                "issn": "",  # Co-author omitted DOI completely
                "academic_year": "2025-26",
                "score": 10.0,
            },
        ]
        grouped, metrics = group_records_by_key(rows, get_journal_dedupe_key, "publication")

        self.assertEqual(len(grouped), 1)
        self.assertEqual(metrics["total_publication_submissions_raw"], 3)
        self.assertEqual(metrics["total_distinct_publications"], 1)
        # All 3 faculty members keep 100% of their personal credit!
        self.assertEqual(metrics["total_distinct_faculty_publication_credits"], 3)
        self.assertEqual(metrics["co_authored_groups_count"], 1)
        self.assertEqual(grouped[0]["faculty_count"], 3)
        self.assertTrue(grouped[0]["is_co_authored"])
        self.assertEqual(grouped[0]["canonical_doi"], "10.1109/cvpr.2016.90")

    def test_layer3_fuzzy_title_clustering_with_typo_and_venue_abbreviation(self):
        rows = [
            {
                "id": 10,
                "faculty_email": "alice@dypiu.ac.in",
                "faculty_name": "Dr. Alice",
                "title": "Federated Learning Architecture for Privacy-Preserving Healthcare Diagnostics",
                "journal": "IEEE Transactions on Biomedical Engineering",
                "issn": "0018-9294",
                "academic_year": "2025-26",
                "score": 15.0,
            },
            {
                "id": 11,
                "faculty_email": "bob@dypiu.ac.in",
                "faculty_name": "Dr. Bob",
                "title": "Federated Learning Architectures for Privacy Preserving Healthcare Diagnostic",
                "journal": "IEEE Trans. Biomedical Engineering",
                "issn": "",
                "academic_year": "2025-26",
                "score": 15.0,
            },
        ]
        grouped, metrics = group_records_by_key(rows, get_journal_dedupe_key, "publication")

        self.assertEqual(len(grouped), 1)
        self.assertEqual(metrics["total_distinct_publications"], 1)
        self.assertEqual(metrics["total_distinct_faculty_publication_credits"], 2)
        self.assertIn("Fuzzy Title Match", grouped[0]["match_reason"])

    def test_safety_brake_different_dois_never_merge_part1_part2(self):
        rows = [
            {
                "id": 20,
                "faculty_email": "alice@dypiu.ac.in",
                "title": "Autonomous Microgrid Voltage Stabilization Under Fault Conditions Part I",
                "doi": "10.1109/TSG.2025.00001",
                "academic_year": "2025-26",
            },
            {
                "id": 21,
                "faculty_email": "bob@dypiu.ac.in",
                "title": "Autonomous Microgrid Voltage Stabilization Under Fault Conditions Part II",
                "doi": "10.1109/TSG.2025.00002",
                "academic_year": "2025-26",
            },
        ]
        grouped, metrics = group_records_by_key(rows, get_journal_dedupe_key, "publication")

        self.assertEqual(len(grouped), 2)
        self.assertEqual(metrics["total_distinct_publications"], 2)
        self.assertEqual(metrics["co_authored_groups_count"], 0)

    def test_safety_brake_different_issns_and_unrelated_journals_never_merge(self):
        rows = [
            {
                "id": 30,
                "faculty_email": "alice@dypiu.ac.in",
                "title": "Quantum Neural Computing",
                "journal": "IEEE Transactions on Neural Networks",
                "issn": "2162-237X",
                "academic_year": "2024-25",
            },
            {
                "id": 31,
                "faculty_email": "bob@dypiu.ac.in",
                "title": "Quantum Neural Computing",
                "journal": "Physical Review Letters",
                "issn": "0031-9007",
                "academic_year": "2024-25",
            },
        ]
        grouped, _ = group_records_by_key(rows, get_journal_dedupe_key, "publication")
        self.assertEqual(len(grouped), 2)

    def test_safety_brake_short_generic_titles_never_false_merge(self):
        rows = [
            {"id": 40, "faculty_email": "a@dypiu.ac.in", "title": "AI Project", "academic_year": "2025-26"},
            {"id": 41, "faculty_email": "b@dypiu.ac.in", "title": "ML Project", "academic_year": "2025-26"},
            {"id": 42, "faculty_email": "c@dypiu.ac.in", "title": "IoT Study", "academic_year": "2025-26"},
        ]
        grouped, _ = group_records_by_key(rows, get_project_dedupe_key, "project")
        self.assertEqual(len(grouped), 3)

    def test_isbn_and_patent_file_no_normalization(self):
        self.assertEqual(extract_canonical_isbn({"isbn": "978-3-16-148410-0"}), "9783161484100")
        self.assertEqual(extract_canonical_isbn({"isbn": "9783161484100"}), "9783161484100")
        self.assertEqual(extract_canonical_file_no({"file_no": "IN 2026/2100-4567"}), "in202621004567")
        self.assertEqual(extract_canonical_doi({"url": "https://doi.org/10.1038/s41586-021-03819-2."}), "10.1038/s41586-021-03819-2")

        books = [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "title": "Distributed Systems", "isbn": "978-3-16-148410-0", "academic_year": "2025-26"},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "title": "Distributed Systems Handbook", "isbn": "9783161484100", "academic_year": "2025-26"},
        ]
        grouped_books, _ = group_records_by_key(books, get_book_dedupe_key, "book")
        self.assertEqual(len(grouped_books), 1)
        self.assertEqual(grouped_books[0]["faculty_count"], 2)

        patents = [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "title": "Smart Irrigation Valve", "file_no": "IN 2026/2100-4567", "academic_year": "2025-26"},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "title": "Smart IoT Irrigation Valve Controller", "file_no": "IN202621004567", "academic_year": "2025-26"},
        ]
        grouped_patents, _ = group_records_by_key(patents, get_patent_dedupe_key, "patent")
        self.assertEqual(len(grouped_patents), 1)
        self.assertEqual(grouped_patents[0]["faculty_count"], 2)

    def test_verified_doi_map_merges_differently_titled_entries(self):
        engine = create_engine("sqlite:///:memory:")
        metadata = MetaData()
        Table(
            "research_verifications",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("title", String),
            Column("identifier", String),
            Column("status", String),
        )
        metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        db = Session()
        db.execute(
            metadata.tables["research_verifications"].insert(),
            [
                {
                    "id": 1,
                    "title": "Attention Is All You Need",
                    "identifier": "10.48550/arXiv.1706.03762",
                    "status": "verified",
                },
                {
                    "id": 2,
                    "title": "Transformer Architecture Paper Attention Mechanism",
                    "identifier": "https://doi.org/10.48550/arXiv.1706.03762",
                    "status": "partial_match",
                },
            ],
        )
        db.commit()

        verified_dois = load_verified_doi_map(db)
        rows = [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "title": "Attention Is All You Need", "academic_year": "2025-26"},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "title": "Transformer Architecture Paper Attention Mechanism", "academic_year": "2025-26"},
        ]
        grouped, _ = group_records_by_key(rows, get_journal_dedupe_key, "publication", verified_dois=verified_dois)
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["canonical_doi"], "10.48550/arxiv.1706.03762")
        self.assertEqual(grouped[0]["faculty_count"], 2)
        db.close()

    def test_conference_coauthored_deduplication(self):
        rows = [
            {"id": 1, "faculty_email": "a@dypiu.ac.in", "title": "Edge AI for Smart Campus Energy Optimization (2026)", "academic_year": "2025-26"},
            {"id": 2, "faculty_email": "b@dypiu.ac.in", "title": "Edge AI for Smart Campus Energy Optimizations", "academic_year": "2025-26"},
        ]
        grouped, metrics = group_records_by_key(rows, get_conference_dedupe_key, "conference")
        self.assertEqual(len(grouped), 1)
        self.assertEqual(metrics["total_distinct_conferences"], 1)
        self.assertEqual(metrics["total_distinct_faculty_conference_credits"], 2)
        self.assertEqual(normalize_title_for_matching("Edge AI — Smart Campus (2026)"), "edge ai smart campus")


class TestJointGrantFundingDeduplicationIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite:///:memory:")
        metadata = MetaData()

        faculty = Table(
            "faculty_profiles",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("full_name", String),
            Column("employee_id", String),
            Column("email", String),
            Column("school", String),
            Column("department", String),
            Column("designation", String),
            Column("is_active", Boolean, default=True),
        )
        internal_projects = Table(
            "research_projects",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("faculty_email", String),
            Column("title", String),
            Column("agency", String),
            Column("sanction_date", String),
            Column("amount", Float),
            Column("role", String),
            Column("project_status", String),
            Column("academic_year", String),
            Column("score", Float),
            Column("hod_score", Float),
            Column("director_score", Float),
            Column("dean_score", Float),
            Column("vc_score", Float),
        )
        external_projects = Table(
            "external_research_projects",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("faculty_email", String),
            Column("title", String),
            Column("agency", String),
            Column("sanction_date", String),
            Column("amount", Float),
            Column("role", String),
            Column("project_status", String),
            Column("academic_year", String),
            Column("score", Float),
            Column("hod_score", Float),
            Column("director_score", Float),
            Column("dean_score", Float),
            Column("vc_score", Float),
        )
        proposals = Table(
            "research_proposals",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("faculty_email", String),
            Column("title", String),
            Column("agency", String),
            Column("duration", String),
            Column("amount", Float),
            Column("academic_year", String),
            Column("score", Float),
        )
        journals = Table(
            "journal_publications",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("faculty_email", String),
            Column("title", String),
            Column("journal", String),
            Column("issn", String),
            Column("indexing", String),
            Column("academic_year", String),
            Column("score", Float),
        )

        metadata.create_all(cls.engine)
        Session = sessionmaker(bind=cls.engine)
        cls.session = Session()

        cls.session.execute(
            faculty.insert(),
            [
                {"id": 1, "full_name": "Dr. Priya Sharma", "employee_id": "E01", "email": "priya@dypiu.ac.in", "school": "SOET", "department": "CSE", "designation": "Professor", "is_active": True},
                {"id": 2, "full_name": "Dr. Rohan Verma", "employee_id": "E02", "email": "rohan@dypiu.ac.in", "school": "SOET", "department": "CSE", "designation": "Associate Professor", "is_active": True},
            ],
        )

        # PI + Co-PI both submit the SAME ₹5,00,000 DST project with slightly different punctuation/title!
        cls.session.execute(
            external_projects.insert(),
            [
                {
                    "id": 1,
                    "faculty_email": "priya@dypiu.ac.in",
                    "title": "Autonomous Drone-Based Crop Disease Detection System",
                    "agency": "DST",
                    "sanction_date": "2025-07-01",
                    "amount": 500000.0,
                    "role": "PI",
                    "project_status": "Ongoing",
                    "academic_year": "2025-26",
                    "score": 20.0,
                    "hod_score": 20.0,
                    "director_score": 20.0,
                    "dean_score": 20.0,
                    "vc_score": 20.0,
                },
                {
                    "id": 2,
                    "faculty_email": "rohan@dypiu.ac.in",
                    "title": "Autonomous Drone Based Crop Disease Detection Systems",
                    "agency": "Department of Science and Technology (DST)",
                    "sanction_date": "2025-07-01",
                    "amount": 500000.0,
                    "role": "Co-PI",
                    "project_status": "Ongoing",
                    "academic_year": "2025-26",
                    "score": 15.0,
                    "hod_score": 15.0,
                    "director_score": 15.0,
                    "dean_score": 15.0,
                    "vc_score": 15.0,
                },
            ],
        )

        # Both also co-authored 1 journal paper (with slightly different capitalization & missing ISSN on Co-Author)
        cls.session.execute(
            journals.insert(),
            [
                {
                    "id": 1,
                    "faculty_email": "priya@dypiu.ac.in",
                    "title": "Explainable Vision Transformers for Agricultural Imaging",
                    "journal": "IEEE Access",
                    "issn": "2169-3536",
                    "indexing": "Q1",
                    "academic_year": "2025-26",
                    "score": 15.0,
                },
                {
                    "id": 2,
                    "faculty_email": "rohan@dypiu.ac.in",
                    "title": "Explainable vision transformers for agricultural imaging (2025)",
                    "journal": "IEEE Access",
                    "issn": "",
                    "indexing": "Q1",
                    "academic_year": "2025-26",
                    "score": 15.0,
                },
            ],
        )

        cls.session.commit()
        cls.proj_service = ProjectsFundingAnalyticsService(cls.session)
        cls.custom_repo = CustomAnalyticsRepository(cls.session)

    @classmethod
    def tearDownClass(cls):
        cls.session.close()
        cls.engine.dispose()

    def test_projects_funding_overview_deduplicates_joint_grant_without_penalizing_copi(self):
        ov = self.proj_service.overview({})
        # Institutional funding & count MUST be 1 project and ₹5,00,000 (NEVER ₹10,00,000!)
        self.assertEqual(ov["funded_project_count"], 1)
        self.assertEqual(ov["total_sanctioned_funding"], 500000.0)
        self.assertEqual(ov["ongoing_projects"], 1)
        self.assertEqual(ov["raw_project_submissions"], 2)
        self.assertEqual(ov["co_authored_project_groups"], 1)
        # Individual faculty credit MUST still count BOTH PI and Co-PI!
        self.assertEqual(ov["faculty_receiving_project_funding"], 2)
        self.assertEqual(ov["principal_investigator_count"], 1)

        # Department funding must also be ₹5,00,000 (not ₹10,00,000), crediting 2 faculty
        depts = self.proj_service.departments(1, 10, {})
        cse = [d for d in depts["items"] if d["department"] == "CSE"][0]
        self.assertEqual(cse["funded_project_count"], 1)
        self.assertEqual(cse["total_sanctioned_funding"], 500000.0)
        self.assertEqual(cse["faculty_receiving_funding"], 2)

        # Individual faculty endpoint still gives BOTH faculty their full project record!
        fac = self.proj_service.faculty(1, 10, {})
        by_email = {item["faculty_email"]: item for item in fac["items"]}
        self.assertEqual(by_email["priya@dypiu.ac.in"]["funded_project_count"], 1)
        self.assertEqual(by_email["rohan@dypiu.ac.in"]["funded_project_count"], 1)

    def test_custom_analytics_research_outputs_deduplicates_papers_and_grants(self):
        user = {"scope": "all", "email": "admin@dypiu.ac.in", "role": "super_admin"}

        def _val(metric: str) -> float:
            res = self.custom_repo.execute_spec(
                CustomChartSpec(
                    dataset="research_outputs",
                    chart_type="bar",
                    group_by="school",
                    metric=metric,
                ),
                user,
            )
            by_label = {pt["label"]: pt["value"] for pt in res["series"]}
            return float(by_label.get("SOET", 0.0))

        self.assertEqual(_val("journal_count"), 1.0)
        self.assertEqual(_val("project_count"), 1.0)
        self.assertEqual(_val("total_outputs"), 2.0)
        self.assertEqual(_val("funding_total"), 500000.0)


if __name__ == "__main__":
    unittest.main()
