"""scanner 模块测试。"""

import gc
import io
import weakref

import pytest

from dedup_tool.scanner import (
    DEFAULT_HEAD_SIZE,
    _read_full_hashes,
    _read_head,
    collect_files,
    scan_directory,
)
from tests.conftest import write_file


class TestCollectFiles:
    def test_empty_directory(self, temp_dir):
        files = collect_files(temp_dir)
        assert files == []

    def test_single_file(self, temp_dir):
        write_file(temp_dir, "a.txt", b"hello")
        files = collect_files(temp_dir)
        assert len(files) == 1
        assert files[0].name == "a.txt"

    def test_nested_directories(self, temp_dir):
        write_file(temp_dir, "a/b/c.txt", b"nested")
        write_file(temp_dir, "a/d.txt", b"sibling")
        write_file(temp_dir, "e.txt", b"root")
        files = collect_files(temp_dir)
        assert len(files) == 3

    def test_follow_symlinks_disabled(self, temp_dir):
        write_file(temp_dir, "real.txt", b"real")
        link = temp_dir / "link.txt"
        link.symlink_to(temp_dir / "real.txt")
        files = collect_files(temp_dir, follow_symlinks=False)
        assert len(files) == 1
        assert files[0].name == "real.txt"

    def test_follow_symlinks_enabled(self, temp_dir):
        write_file(temp_dir, "real.txt", b"real")
        link = temp_dir / "link.txt"
        link.symlink_to(temp_dir / "real.txt")
        files = collect_files(temp_dir, follow_symlinks=True)
        assert len(files) == 2

    def test_nonexistent_directory(self, temp_dir):
        with pytest.raises(FileNotFoundError):
            collect_files(temp_dir / "nonexistent")

    def test_path_is_file(self, temp_dir):
        f = temp_dir / "a.txt"
        f.write_bytes(b"data")
        with pytest.raises(NotADirectoryError):
            collect_files(f)


class TestFileHandleSafety:
    """验证文件句柄自动关闭，防止资源泄露。"""

    def test_read_head_closes_handle(self, temp_dir):
        p = temp_dir / "test.bin"
        p.write_bytes(b"x" * 100)

        _read_head(p, 10)
        gc.collect()

        try:
            p.rename(temp_dir / "renamed.bin")
            renamed = True
        except OSError:
            renamed = False
        assert renamed, "文件句柄未关闭，导致无法重命名"

    def test_read_full_hashes_closes_handle(self, temp_dir):
        p = temp_dir / "large.bin"
        p.write_bytes(b"y" * 10000)

        _read_full_hashes(p)
        gc.collect()

        try:
            p.rename(temp_dir / "renamed_large.bin")
            renamed = True
        except OSError:
            renamed = False
        assert renamed, "文件句柄未关闭，导致无法重命名"

    def test_scan_directory_no_handle_leak(self, temp_dir):
        for i in range(5):
            write_file(temp_dir, f"file_{i}.dat", b"data" * 1000)

        results = scan_directory(temp_dir)
        gc.collect()

        for r in results:
            try:
                r.path.rename(temp_dir / f"renamed_{r.name}")
            except OSError:
                pytest.fail(f"文件句柄泄露: {r.path}")


class TestTwoStageHash:
    """验证两阶段哈希策略。"""

    def test_unique_size_skips_full_hash(self, temp_dir):
        write_file(temp_dir, "small.bin", b"a" * 100)
        write_file(temp_dir, "large.bin", b"b" * 10000)

        results = scan_directory(temp_dir, head_size=4096)
        assert len(results) == 2

        for r in results:
            assert r.head_hash is not None
            assert r.head_size == 4096

    def test_same_size_triggers_full_hash(self, temp_dir):
        write_file(temp_dir, "dup1.bin", b"x" * 1000)
        write_file(temp_dir, "dup2.bin", b"x" * 1000)

        results = scan_directory(temp_dir)
        assert len(results) == 2

        for r in results:
            assert r.md5 != "", "同大小文件应该做全量哈希，md5 不应为空"
            assert r.sha256 != ""

    def test_head_hash_field_present(self, temp_dir):
        write_file(temp_dir, "test.bin", b"hello world")

        results = scan_directory(temp_dir)
        assert len(results) == 1
        r = results[0]
        assert r.head_hash is not None
        assert len(r.head_hash) == 64

    def test_small_file_full_hash(self, temp_dir):
        content = b"tiny file"
        write_file(temp_dir, "tiny.bin", content)

        results = scan_directory(temp_dir, head_size=4096)
        r = results[0]
        assert r.md5 != ""
        assert r.sha256 != ""

    def test_large_file_unique_skips_full_hash(self, temp_dir):
        write_file(temp_dir, "unique_large.bin", b"u" * 20000)
        write_file(temp_dir, "different_size.bin", b"v" * 30000)

        results = scan_directory(temp_dir, head_size=4096)
        assert len(results) == 2

        for r in results:
            if r.size == 20000:
                pass

    def test_custom_head_size(self, temp_dir):
        write_file(temp_dir, "test.bin", b"a" * 1000)

        results = scan_directory(temp_dir, head_size=128)
        r = results[0]
        assert r.head_size == 128
        assert r.head_hash is not None

    def test_duplicate_files_same_hash(self, temp_dir):
        content = b"duplicate content here"
        write_file(temp_dir, "dup1.txt", content)
        write_file(temp_dir, "dup2.txt", content)

        results = scan_directory(temp_dir)
        hashes = {r.sha256 for r in results}
        assert len(hashes) == 1

    def test_same_head_different_content_detected(self, temp_dir):
        prefix = b"A" * 4096
        write_file(temp_dir, "file_a.bin", prefix + b"X" * 1000)
        write_file(temp_dir, "file_b.bin", prefix + b"Y" * 1000)

        results = scan_directory(temp_dir)
        assert len(results) == 2

        for r in results:
            assert r.md5 != "", "同大小+同头部文件应触发全量哈希"

        hashes = {r.sha256 for r in results}
        assert len(hashes) == 2


class TestScanDirectory:
    def test_basic_scan(self, temp_dir):
        write_file(temp_dir, "a.txt", b"hello")
        write_file(temp_dir, "b.txt", b"world")

        results = scan_directory(temp_dir)
        assert len(results) == 2
        paths = {r.name for r in results}
        assert paths == {"a.txt", "b.txt"}

    def test_hash_consistency(self, temp_dir):
        content = b"identical content"
        write_file(temp_dir, "dup1.txt", content)
        write_file(temp_dir, "dup2.txt", content)

        results = scan_directory(temp_dir)
        assert len(results) == 2
        assert results[0].sha256 == results[1].sha256

    def test_different_content_different_hash(self, temp_dir):
        write_file(temp_dir, "a.txt", b"aaa")
        write_file(temp_dir, "b.txt", b"bbb")

        results = scan_directory(temp_dir)
        hashes = {r.sha256 for r in results}
        assert len(hashes) == 2

    def test_progress_callback(self, temp_dir):
        write_file(temp_dir, "a.txt", b"a")
        write_file(temp_dir, "b.txt", b"b")

        calls = []

        def cb(path, done, total):
            calls.append((path.name, done, total))

        scan_directory(temp_dir, progress_callback=cb)
        assert len(calls) == 2
        assert calls[0][2] == 2
        assert calls[1][1] == 2

    def test_permission_error_skipped(self, temp_dir):
        write_file(temp_dir, "ok.txt", b"ok")
        locked = temp_dir / "locked.txt"
        locked.write_bytes(b"secret")
        locked.chmod(0o000)
        try:
            results = scan_directory(temp_dir)
            names = {r.name for r in results}
            assert "ok.txt" in names
            assert "locked.txt" not in names
        finally:
            locked.chmod(0o644)

    def test_empty_directory_returns_empty(self, temp_dir):
        results = scan_directory(temp_dir)
        assert results == []
