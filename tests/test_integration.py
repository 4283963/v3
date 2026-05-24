"""端到端集成测试。"""

import json
from pathlib import Path

import pytest

from dedup_tool.analyzer import analyze
from dedup_tool.report import generate_json_report, generate_text_report
from dedup_tool.scanner import scan_directory
from tests.conftest import write_file


class TestEndToEnd:
    def test_full_pipeline(self, temp_dir):
        write_file(temp_dir, "photos/IMG_001.jpg", b"photo content 1")
        write_file(temp_dir, "photos/IMG_002.jpg", b"photo content 2")
        write_file(temp_dir, "photos/IMG_003.jpg", b"photo content 2")
        write_file(temp_dir, "docs/report_v1.pdf", b"report v1")
        write_file(temp_dir, "docs/report_v2.pdf", b"report v2 final")
        write_file(temp_dir, "docs/report_final.pdf", b"report v2 final")
        write_file(temp_dir, "misc/notes.txt", b"unique notes")

        files = scan_directory(temp_dir)
        assert len(files) == 7

        result = analyze(files, name_similarity_threshold=0.7)

        assert result.total_files == 7

        assert len(result.duplicate_groups) == 2

        report_text = generate_text_report(result)
        assert "总文件数:       7" in report_text
        assert "完全重复文件" in report_text

        report_json = generate_json_report(result)
        data = json.loads(report_json)
        assert data["summary"]["total_files"] == 7
        assert len(data["duplicate_groups"]) >= 1

    def test_no_duplicates_no_fragments(self, temp_dir):
        write_file(temp_dir, "a.pdf", b"aaa")
        write_file(temp_dir, "b.jpg", b"bbb")

        files = scan_directory(temp_dir)
        result = analyze(files)

        assert result.duplicate_groups == []
        assert result.suspected_fragments == []

    def test_large_directory_hierarchy(self, temp_dir):
        for i in range(20):
            write_file(temp_dir, f"level1/level2/file_{i:03d}.dat", f"data_{i}".encode())

        for i in range(5):
            write_file(temp_dir, f"level1/other/file_{i:03d}.dat", f"other_{i}".encode())

        files = scan_directory(temp_dir)
        assert len(files) == 25

        result = analyze(files)
        assert result.total_files == 25
