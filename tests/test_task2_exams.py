"""
Tests for Task 2: exam configuration and query builder.
No live API credentials required.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _reload():
    """Bust the exam config cache before each test that needs a clean slate."""
    from app.exams.exam_config import reload_exams
    reload_exams()


# ── ExamConfig loading ────────────────────────────────────────────────────────

class TestExamConfigLoading:

    def setup_method(self):
        _reload()

    def test_all_nine_exams_load(self):
        """All 9 configured exams load without error."""
        from app.exams.exam_config import get_all_exams
        exams = get_all_exams()
        assert len(exams) == 9

    def test_expected_codes_present(self):
        """Every expected exam code is present."""
        from app.exams.exam_config import get_all_exams
        codes = {e.code for e in get_all_exams()}
        expected = {
            "JEE_MAIN", "JEE_ADVANCED", "CUET_UG", "VITEEE",
            "UGEE", "TG_EAPCET", "ISI", "GITAM_GAT", "INSPIRE_SHE",
        }
        assert expected == codes

    def test_all_active_by_default(self):
        """All 9 exams are active by default."""
        from app.exams.exam_config import get_active_exams
        exams = get_active_exams()
        assert len(exams) == 9

    def test_get_exam_by_code(self):
        """get_exam_by_code returns the correct exam."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.name == "JEE Main"
        assert "2027" in exam.cycle

    def test_get_exam_by_code_case_insensitive(self):
        """get_exam_by_code is case-insensitive."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("jee_main")
        assert exam.code == "JEE_MAIN"

    def test_get_exam_by_code_unknown_raises(self):
        """get_exam_by_code raises UnknownExamError for unknown codes."""
        from app.exams.exam_config import get_exam_by_code
        from app.core.exceptions import UnknownExamError
        with pytest.raises(UnknownExamError):
            get_exam_by_code("NONEXISTENT_EXAM")

    def test_every_exam_has_official_domains(self):
        """Every exam has at least one official domain."""
        from app.exams.exam_config import get_all_exams
        for exam in get_all_exams():
            assert exam.official_domains, f"{exam.code} has no official_domains"

    def test_every_exam_has_queries(self):
        """Every exam has at least one routine and one full query."""
        from app.exams.exam_config import get_all_exams
        for exam in get_all_exams():
            assert exam.routine_queries, f"{exam.code} has no routine_queries"
            assert exam.full_queries,    f"{exam.code} has no full_queries"

    def test_inspire_she_has_academic_cycle(self):
        """INSPIRE-SHE uses the academic year cycle format."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("INSPIRE_SHE")
        assert "-" in exam.cycle  # e.g. "2026-27"

    def test_find_exam_by_name_alias(self):
        """find_exam_by_name matches on aliases."""
        from app.exams.exam_config import find_exam_by_name
        exam = find_exam_by_name("TS EAMCET")
        assert exam is not None
        assert exam.code == "TG_EAPCET"

    def test_find_exam_by_name_returns_none_for_unknown(self):
        """find_exam_by_name returns None for unrecognised names."""
        from app.exams.exam_config import find_exam_by_name
        assert find_exam_by_name("COMPLETELY UNKNOWN EXAM XYZ") is None

    def test_inactive_exam_excluded_from_active(self, tmp_path, monkeypatch):
        """An exam with is_active=false is excluded from get_active_exams()."""
        import app.exams.exam_config as ec

        yaml_content = textwrap.dedent("""\
            exams:
              - code: FAKE_EXAM
                name: Fake Exam
                cycle: "2027"
                is_active: false
                domains_reviewed: false
                official_domains:
                  - fake.example.com
                application_domains:
                  - fake.example.com
                routine_queries:
                  - "fake exam 2027 registration"
                full_queries:
                  - "fake exam 2027 registration open"
        """)
        fake_yaml = tmp_path / "exams.yaml"
        fake_yaml.write_text(yaml_content, encoding="utf-8")
        monkeypatch.setattr(ec, "_YAML_PATH", fake_yaml)
        ec._load_all_exams.cache_clear()

        active = ec.get_active_exams()
        assert len(active) == 0

        ec._load_all_exams.cache_clear()

    def test_bad_yaml_raises_exam_config_error(self, tmp_path, monkeypatch):
        """Malformed YAML raises ExamConfigError."""
        import app.exams.exam_config as ec
        from app.core.exceptions import ExamConfigError

        fake_yaml = tmp_path / "exams.yaml"
        fake_yaml.write_text(": bad: yaml: [[[", encoding="utf-8")
        monkeypatch.setattr(ec, "_YAML_PATH", fake_yaml)
        ec._load_all_exams.cache_clear()

        with pytest.raises(ExamConfigError):
            ec.get_all_exams()

        ec._load_all_exams.cache_clear()

    def test_missing_yaml_raises_exam_config_error(self, tmp_path, monkeypatch):
        """Missing exams.yaml raises ExamConfigError."""
        import app.exams.exam_config as ec
        from app.core.exceptions import ExamConfigError

        monkeypatch.setattr(ec, "_YAML_PATH", tmp_path / "nonexistent.yaml")
        ec._load_all_exams.cache_clear()

        with pytest.raises(ExamConfigError):
            ec.get_all_exams()

        ec._load_all_exams.cache_clear()


# ── Domain validation ─────────────────────────────────────────────────────────

class TestDomainValidation:

    def setup_method(self):
        _reload()

    def test_exact_official_domain_match(self):
        """Exact official domain is accepted."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.is_official_domain("https://jeemain.nta.nic.in/notice") is True

    def test_subdomain_of_official_domain_accepted(self):
        """A subdomain of an official domain is accepted."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.is_official_domain("https://results.nta.ac.in/page") is True

    def test_lookalike_domain_rejected(self):
        """jeemain.nta.nic.in.attacker.net must NOT match nta.ac.in."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.is_official_domain(
            "https://jeemain.nta.nic.in.attacker.net/fake"
        ) is False

    def test_unrelated_domain_rejected(self):
        """A completely unrelated domain is rejected."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.is_official_domain("https://sarkariresult.com/jee") is False

    def test_empty_url_rejected(self):
        """Empty or malformed URL returns False safely."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("JEE_MAIN")
        assert exam.is_official_domain("") is False

    def test_application_domain_also_accepted(self):
        """Application portal domain is accepted as official."""
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("VITEEE")
        assert exam.is_official_domain("https://viteee.vit.ac.in/apply") is True

    def test_domain_in_yaml_must_be_hostname_not_url(self, tmp_path, monkeypatch):
        """A domain entry that looks like a URL raises ExamConfigError."""
        import app.exams.exam_config as ec
        from app.core.exceptions import ExamConfigError
        import textwrap

        bad_yaml = textwrap.dedent("""\
            exams:
              - code: BAD_EXAM
                name: Bad Exam
                cycle: "2027"
                is_active: true
                domains_reviewed: false
                official_domains:
                  - https://bad.example.com
                application_domains:
                  - bad.example.com
                routine_queries:
                  - "bad exam 2027"
                full_queries:
                  - "bad exam 2027 registration"
        """)
        fake_yaml = tmp_path / "exams.yaml"
        fake_yaml.write_text(bad_yaml, encoding="utf-8")
        monkeypatch.setattr(ec, "_YAML_PATH", fake_yaml)
        ec._load_all_exams.cache_clear()

        with pytest.raises(ExamConfigError):
            ec.get_all_exams()

        ec._load_all_exams.cache_clear()


# ── Query builder ─────────────────────────────────────────────────────────────

class TestQueryBuilder:

    def setup_method(self):
        _reload()

    def test_routine_queries_returned_in_routine_mode(self):
        """build_queries returns routine_queries in ROUTINE mode."""
        from app.exams.exam_config import get_exam_by_code
        from app.exams.query_builder import build_queries, ScanMode
        exam = get_exam_by_code("JEE_MAIN")
        queries = build_queries(exam, ScanMode.ROUTINE)
        assert queries == exam.routine_queries

    def test_full_queries_returned_in_full_mode(self):
        """build_queries returns full_queries in FULL mode."""
        from app.exams.exam_config import get_exam_by_code
        from app.exams.query_builder import build_queries, ScanMode
        exam = get_exam_by_code("JEE_MAIN")
        queries = build_queries(exam, ScanMode.FULL)
        assert queries == exam.full_queries

    def test_full_queries_longer_than_routine(self):
        """Full mode has more queries than routine mode for every exam."""
        from app.exams.exam_config import get_active_exams
        from app.exams.query_builder import build_queries, ScanMode
        for exam in get_active_exams():
            routine = build_queries(exam, ScanMode.ROUTINE)
            full    = build_queries(exam, ScanMode.FULL)
            assert len(full) >= len(routine), (
                f"{exam.code}: full queries ({len(full)}) should be >= "
                f"routine queries ({len(routine)})"
            )

    def test_inactive_exam_returns_empty_list(self, tmp_path, monkeypatch):
        """build_queries returns [] for an inactive exam."""
        import app.exams.exam_config as ec
        import textwrap

        yaml_content = textwrap.dedent("""\
            exams:
              - code: INACTIVE_EXAM
                name: Inactive Exam
                cycle: "2027"
                is_active: false
                domains_reviewed: false
                official_domains:
                  - inactive.example.com
                application_domains:
                  - inactive.example.com
                routine_queries:
                  - "inactive exam 2027 registration"
                full_queries:
                  - "inactive exam 2027 open"
        """)
        fake_yaml = tmp_path / "exams.yaml"
        fake_yaml.write_text(yaml_content, encoding="utf-8")
        monkeypatch.setattr(ec, "_YAML_PATH", fake_yaml)
        ec._load_all_exams.cache_clear()

        from app.exams.query_builder import build_queries, ScanMode
        exam = ec.get_all_exams()[0]
        assert build_queries(exam, ScanMode.ROUTINE) == []
        assert build_queries(exam, ScanMode.FULL) == []

        ec._load_all_exams.cache_clear()

    def test_build_all_queries_covers_all_active_exams(self):
        """build_all_queries returns an entry for every active exam."""
        from app.exams.exam_config import get_active_exams
        from app.exams.query_builder import build_all_queries, ScanMode
        exams = get_active_exams()
        result = build_all_queries(exams, ScanMode.ROUTINE)
        assert set(result.keys()) == {e.code for e in exams}

    def test_queries_contain_cycle_year(self):
        """Every query for a standard exam contains its cycle year."""
        from app.exams.exam_config import get_exam_by_code
        from app.exams.query_builder import build_queries, ScanMode
        exam = get_exam_by_code("JEE_MAIN")
        for q in build_queries(exam, ScanMode.FULL):
            assert exam.cycle in q, (
                f"Query '{q}' does not contain cycle year '{exam.cycle}'"
            )

    def test_queries_are_independent_copies(self):
        """Mutating the returned list does not affect the exam config."""
        from app.exams.exam_config import get_exam_by_code
        from app.exams.query_builder import build_queries, ScanMode
        exam = get_exam_by_code("CUET_UG")
        q1 = build_queries(exam, ScanMode.ROUTINE)
        q1.append("INJECTED")
        q2 = build_queries(exam, ScanMode.ROUTINE)
        assert "INJECTED" not in q2
