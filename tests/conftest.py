"""共享测试 fixture 和工具函数。"""

import hashlib
import tempfile
from pathlib import Path
from typing import Optional

import pytest

from dedup_tool.models import FileInfo


@pytest.fixture
def temp_dir():
    """创建一个临时目录，测试结束后自动清理。"""
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def _compute_hashes(content: bytes) -> tuple[str, str]:
    return hashlib.md5(content).hexdigest(), hashlib.sha256(content).hexdigest()


def _compute_head_hash(content: bytes, head_size: int = 4096) -> str:
    return hashlib.sha256(content[:head_size]).hexdigest()


def make_file_info(
    path: Path,
    content: bytes,
    head_size: int = 4096,
    head_hash: Optional[str] = None,
) -> FileInfo:
    """创建一个 FileInfo 对象（不写磁盘，仅用于测试 analyzer）。

    模拟两阶段哈希策略：如果内容长度 > head_size 且提供了 head_hash，
    则 md5 设为空（表示未做全量计算），sha256 使用 head_hash 作为近似值。
    否则计算完整哈希。
    """
    if head_hash is None:
        head_hash = _compute_head_hash(content, head_size)

    if len(content) <= head_size:
        md5, sha256 = _compute_hashes(content)
        return FileInfo(
            path=path, size=len(content),
            md5=md5, sha256=sha256,
            head_hash=head_hash, head_size=head_size,
        )
    else:
        return FileInfo(
            path=path, size=len(content),
            md5="", sha256=head_hash,
            head_hash=head_hash, head_size=head_size,
        )


def write_file(root: Path, rel_path: str, content: bytes) -> FileInfo:
    """在临时目录中写入文件并返回对应的 FileInfo（含完整哈希）。"""
    p = root / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    md5, sha256 = _compute_hashes(content)
    head_hash = _compute_head_hash(content)
    return FileInfo(
        path=p, size=len(content),
        md5=md5, sha256=sha256,
        head_hash=head_hash, head_size=4096,
    )
