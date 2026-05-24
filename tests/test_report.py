"""report 模块测试。"""

import json
from pathlib import Path

import pytest

from dedup_tool.models import AnalysisResult, DuplicateGroup, SuspectedFragmentGroup
from dedup_tool.report import generate_json_report, generate_text_report, write_report
from tests.conftest import make_file_info


def _fi(name, content):
    return make_file_info(path=Path(f"/tmp/{name}"), content=content)


@pytest.fixture
def sample_result():
    dup_group = DuplicateGroup(
        hash_value="abc123",
        files=[
            _fi("dup1.txt", b"same"),
            _fi("dup2.txt", b"same"),
        ],
    )
    frag_group = SuspectedFragmentGroup(
        representative="IMG_001.jpg",
        similarity=0.85,
        files=[
            _fi("IMG_001.jpg", b"a"),
            _fi("IMG_002.jpg", b"b"),
        ],
    )
    return AnalysisResult(
        total_files=5,
        total_bytes=1024,
        duplicate_groups=[dup_group],
        suspected_fragments=[frag_group],
    )


class TestTextReport:
    def test_contains_summary(self, sample_result):
        report = generate_text_report(sample_result)
        assert "总文件数:       5" in report
        assert "重复文件组数:   1" in report
        assert "疑似碎片组数:   1" in report

    def test_contains_duplicate_group(self, sample_result):
        report = generate_text_report(sample_result)
        assert "完全重复文件" in report
        assert "dup1.txt" in report
        assert "dup2.txt" in report

    def test_contains_fragment_group(self, sample_result):
        report = generate_text_report(sample_result)
        assert "疑似碎片" in report
        assert "IMG_001.jpg" in report

    def test_empty_result(self):
        result = AnalysisResult(
            total_files=0,
            total_bytes=0,
            duplicate_groups=[],
            suspected_fragments=[],
        )
        report = generate_text_report(result)
        assert "总文件数:       0" in report
        assert "未发现完全重复的文件" in report
        assert "未发现疑似碎片" in report


class TestJsonReport:
    def test_valid_json(self, sample_result):
        report = generate_json_report(sample_result)
        data = json.loads(report)
        assert "summary" in data
        assert "duplicate_groups" in data
        assert "suspected_fragments" in data

    def test_summary_fields(self, sample_result):
        data = json.loads(generate_json_report(sample_result))
        s = data["summary"]
        assert s["total_files"] == 5
        assert s["total_bytes"] == 1024
        assert s["duplicate_groups_count"] == 1
        assert s["suspected_fragments_count"] == 1

    def test_duplicate_group_structure(self, sample_result):
        data = json.loads(generate_json_report(sample_result))
        dup = data["duplicate_groups"][0]
        assert dup["hash"] == "abc123"
        assert dup["file_count"] == 2
        assert len(dup["files"]) == 2

    def test_fragment_group_structure(self, sample_result):
        data = json.loads(generate_json_report(sample_result))
        frag = data["suspected_fragments"][0]
        assert frag["representative"] == "IMG_001.jpg"
        assert frag["similarity"] == 0.85
        assert len(frag["files"]) == 2

    def test_json_contains_expected_keys(self, sample_result):
        report = generate_json_report(sample_result)
        data = json.loads(report)
        assert "duplicate_groups" in data
        assert data["summary"]["duplicate_files_count"] == 2


class TestWriteReport:
    def test_to_file(self, sample_result, tmp_path):
        output = tmp_path / "report.txt"
        content = write_report(sample_result, output_path=output, fmt="text")
        assert output.read_text() == content

    def test_to_file_json(self, sample_result, tmp_path):
        output = tmp_path / "report.json"
        content = write_report(sample_result, output_path=output, fmt="json")
        json.loads(output.read_text())

    def test_no_output_path(self, sample_result):
        content = write_report(sample_result, fmt="text")
        assert "总文件数" in content
