"""
扫描模块：递归遍历文件夹，计算每个文件的哈希值。

只负责数据采集，输出 `FileInfo` 列表。
与分析模块完全解耦——不做任何去重或相似性判断。

优化策略（两阶段哈希）：
  阶段 1 — 快速预筛：仅读取文件元信息（stat）和头部 N 字节（head_hash），
           按 (size, head_hash) 分组。
  阶段 2 — 精确比对：只有 (size, head_hash) 同组的文件才读取全量内容
           计算 MD5 + SHA256。

对于大小唯一或头部哈希唯一的文件，只需一次 stat() 调用加一次
少量 I/O，避免对海量唯一文件做全量读取。

所有文件流均使用 with 上下文管理器，确保句柄自动关闭，
杜绝资源泄露导致的崩溃。
"""

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .models import FileInfo

ProgressCallback = Callable[[Path, int, int], None]
"""进度回调签名：(当前路径, 已处理数, 总数)"""

DEFAULT_HEAD_SIZE = 4096


@dataclass
class _FileCandidate:
    """扫描中间态：存储尚未完成全量哈希计算的文件信息。"""
    path: Path
    size: int
    head_hash: Optional[str] = None
    md5: Optional[str] = None
    sha256: Optional[str] = None


def _read_head(path: Path, head_size: int) -> bytes:
    """读取文件头部数据。使用 with 确保句柄自动关闭。"""
    with open(path, "rb") as f:
        return f.read(head_size)


def _read_full_hashes(path: Path, chunk_size: int = 65536) -> Tuple[str, str]:
    """
    读取全文件内容，同时计算 MD5 和 SHA256。
    使用 with 确保句柄自动关闭，杜绝资源泄露。
    """
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest()


def _sha256_of(data: bytes) -> str:
    """计算字节串的 SHA256。"""
    return hashlib.sha256(data).hexdigest()


def collect_files(root: Path, follow_symlinks: bool = False) -> List[Path]:
    """递归收集所有文件路径（仅文件，不包含目录）。"""
    if not root.exists():
        raise FileNotFoundError(f"目录不存在: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"路径不是目录: {root}")

    files: List[Path] = []
    for p in root.rglob("*"):
        if p.is_file() and (follow_symlinks or not p.is_symlink()):
            files.append(p)
    return files


def scan_directory(
    root: Path,
    progress_callback: Optional[ProgressCallback] = None,
    follow_symlinks: bool = False,
    head_size: int = DEFAULT_HEAD_SIZE,
) -> List[FileInfo]:
    """
    扫描指定目录下所有文件，采用两阶段哈希策略。

    阶段 1: 对每个文件做 stat() 获取大小，按大小分组。
             仅对同大小文件读取头部计算 head_hash。
    阶段 2: 对 (size, head_hash) 同组的文件才做全量 MD5+SHA256。
             唯一文件只需 head_hash，跳过全量读取。

    参数:
        root: 待扫描的根目录
        progress_callback: 可选的进度回调
        follow_symlinks: 是否跟随符号链接
        head_size: 预筛阶段读取的头部字节数（默认 4KB）

    返回:
        FileInfo 对象列表
    """
    file_paths = collect_files(root, follow_symlinks=follow_symlinks)
    total = len(file_paths)
    if total == 0:
        return []

    candidates: List[_FileCandidate] = []

    for idx, file_path in enumerate(file_paths, 1):
        try:
            size = file_path.stat().st_size
            candidates.append(_FileCandidate(path=file_path, size=size))
        except (PermissionError, OSError):
            if progress_callback:
                progress_callback(file_path, idx, total)
            continue

        if progress_callback:
            progress_callback(file_path, idx, total)

    if not candidates:
        return []

    size_groups: Dict[int, List[_FileCandidate]] = defaultdict(list)
    for c in candidates:
        size_groups[c.size].append(c)

    for size, group in size_groups.items():
        if len(group) == 1:
            c = group[0]
            if c.size <= head_size:
                try:
                    md5_h, sha256_h = _read_full_hashes(c.path)
                    c.head_hash = sha256_h
                    c.md5 = md5_h
                    c.sha256 = sha256_h
                except (PermissionError, OSError):
                    continue
            else:
                try:
                    head_bytes = _read_head(c.path, head_size)
                    c.head_hash = _sha256_of(head_bytes)
                except (PermissionError, OSError):
                    continue

                c.md5 = ""
                c.sha256 = c.head_hash
        else:
            for c in group:
                try:
                    head_bytes = _read_head(c.path, head_size)
                    c.head_hash = _sha256_of(head_bytes)
                except (PermissionError, OSError):
                    continue

    head_groups: Dict[Tuple[int, str], List[_FileCandidate]] = defaultdict(list)
    for c in candidates:
        if c.head_hash is not None:
            head_groups[(c.size, c.head_hash)].append(c)

    for key, group in head_groups.items():
        if len(group) == 1:
            c = group[0]
            if c.sha256 is None:
                c.sha256 = c.head_hash
            if not c.md5:
                c.md5 = ""
        else:
            for c in group:
                if c.md5:
                    continue
                try:
                    md5_h, sha256_h = _read_full_hashes(c.path)
                    c.md5 = md5_h
                    c.sha256 = sha256_h
                except (PermissionError, OSError):
                    continue

    results: List[FileInfo] = []
    for c in candidates:
        if c.sha256 is None:
            continue
        results.append(FileInfo(
            path=c.path,
            size=c.size,
            md5=c.md5 or "",
            sha256=c.sha256,
            head_hash=c.head_hash,
            head_size=head_size,
        ))

    return results
