"""analyzer 模块测试。"""

import pytest

from pathlib import Path

from dedup_tool.analyzer import analyze, _find_duplicates, _find_suspected_fragments
from tests.conftest import make_file_info


def _fi(name, content, path=None):
    return make_file_info(
        path=Path(path or ("/tmp/" + name)),
        content=content,
    )


class TestFindDuplicates:
    def test_no_duplicates(self):
        files = [
            _fi("a.txt", b"aaa"),
            _fi("b.txt", b"bbb"),
        ]
        groups = _find_duplicates(files)
        assert groups == []

    def test_simple_duplicate(self):
        content = b"same"
        files = [
            _fi("dup1.txt", content),
            _fi("dup2.txt", content),
            _fi("unique.txt", b"different"),
        ]
        groups = _find_duplicates(files)
        assert len(groups) == 1
        assert len(groups[0].files) == 2
        assert {f.name for f in groups[0].files} == {"dup1.txt", "dup2.txt"}

    def test_multiple_duplicate_groups(self):
        files = [
            _fi("a1.txt", b"AAA"),
            _fi("a2.txt", b"AAA"),
            _fi("b1.txt", b"BBB"),
            _fi("b2.txt", b"BBB"),
            _fi("b3.txt", b"BBB"),
        ]
        groups = _find_duplicates(files)
        assert len(groups) == 2
        sizes = {len(g.files) for g in groups}
        assert sizes == {2, 3}

    def test_wasted_bytes_calculation(self):
        content = b"x" * 100
        files = [
            _fi("a.txt", content),
            _fi("b.txt", content),
            _fi("c.txt", content),
        ]
        groups = _find_duplicates(files)
        assert groups[0].wasted_bytes == 200

    def test_empty_list(self):
        assert _find_duplicates([]) == []

    def test_single_file(self):
        files = [_fi("only.txt", b"data")]
        assert _find_duplicates(files) == []


class TestFindSuspectedFragments:
    def test_similar_names_different_content(self):
        files = [
            _fi("IMG_2024_001.jpg", b"content_a"),
            _fi("IMG_2024_002.jpg", b"content_b"),
        ]
        fragments = _find_suspected_fragments(files, threshold=0.7)
        assert len(fragments) == 1
        assert len(fragments[0].files) == 2

    def test_different_names_no_match(self):
        files = [
            _fi("report.pdf", b"aaa"),
            _fi("holiday.jpg", b"bbb"),
        ]
        fragments = _find_suspected_fragments(files, threshold=0.7)
        assert fragments == []

    def test_identical_content_not_fragment(self):
        content = b"same content"
        files = [
            _fi("IMG_001.jpg", content),
            _fi("IMG_002.jpg", content),
        ]
        fragments = _find_suspected_fragments(files, threshold=0.7)
        assert len(fragments) == 0

    def test_three_similar_files(self):
        files = [
            _fi("vacation_001.jpg", b"a"),
            _fi("vacation_002.jpg", b"b"),
            _fi("vacation_003.jpg", b"c"),
        ]
        fragments = _find_suspected_fragments(files, threshold=0.7)
        assert len(fragments) == 1
        assert len(fragments[0].files) == 3

    def test_empty_list(self):
        assert _find_suspected_fragments([], threshold=0.7) == []

    def test_single_file(self):
        files = [_fi("only.txt", b"data")]
        assert _find_suspected_fragments(files, threshold=0.7) == []


class TestAnalyze:
    def test_full_analysis(self):
        files = [
            _fi("dup1.txt", b"same"),
            _fi("dup2.txt", b"same"),
            _fi("IMG_001.jpg", b"a"),
            _fi("IMG_002.jpg", b"b"),
            _fi("unique.pdf", b"unique"),
        ]
        result = analyze(files)

        assert result.total_files == 5
        assert len(result.duplicate_groups) == 1
        assert len(result.suspected_fragments) == 1
        assert result.duplicate_files_count == 2

    def test_all_unique(self):
        files = [
            _fi("annual_report_2024.pdf", b"a"),
            _fi("family_vacation_photo.jpg", b"b"),
        ]
        result = analyze(files)
        assert result.duplicate_groups == []
        assert result.suspected_fragments == []

    def test_custom_threshold(self):
        files = [
            _fi("abc_123.txt", b"a"),
            _fi("abc_456.txt", b"b"),
        ]
        result_low = analyze(files, name_similarity_threshold=0.5)
        result_high = analyze(files, name_similarity_threshold=0.9)

        assert len(result_low.suspected_fragments) >= 1
        assert result_high.suspected_fragments == []
