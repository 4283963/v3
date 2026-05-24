"""
数据模型模块 —— 扫描模块和分析模块之间的契约。

扫描模块产出 `FileInfo` 列表，分析模块消费 `FileInfo` 列表，
两者通过该模块解耦，互不依赖。
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class FileInfo:
    """单个文件的扫描结果（不可变数据对象）。

    两阶段哈希策略：
      - head_hash: 文件头部（前 head_size 字节）的 SHA256，用于快速预筛
      - sha256: 全文件 SHA256，仅在 head_hash 匹配时才需要计算
      - md5: 全文件 MD5，作为补充校验
    """
    path: Path
    size: int
    md5: str
    sha256: str
    head_hash: Optional[str] = None
    head_size: int = 4096

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class DuplicateGroup:
    """一组内容完全相同的文件（哈希值一致）。"""
    hash_value: str
    files: List[FileInfo] = field(default_factory=list)

    @property
    def wasted_bytes(self) -> int:
        if len(self.files) <= 1:
            return 0
        return self.files[0].size * (len(self.files) - 1)


@dataclass
class SuspectedFragmentGroup:
    """疑似碎片组：文件名相似但内容不同的文件集合。"""
    representative: str
    similarity: float
    files: List[FileInfo] = field(default_factory=list)


@dataclass
class TrashSuggestion:
    """回收站建议：哪些重复文件可以移动到回收站。

    策略：保留每组中路径最短/修改时间最新的文件作为"原件"，
    其余文件建议移动到回收站。
    """
    keep_file: str
    trash_files: List[str]
    single_size: int
    reclaimable_bytes: int


@dataclass
class FolderNode:
    """文件夹节点：用于构建树状存储结构图。

    每个节点记录该文件夹下的重复文件统计信息，
    以及可以直接生成回收站脚本的建议。
    """
    path: str
    name: str
    total_files: int = 0
    duplicate_files: int = 0
    wasted_bytes: int = 0
    duplicate_groups: List[Dict] = field(default_factory=list)
    trash_suggestions: List[TrashSuggestion] = field(default_factory=list)
    children: Dict[str, "FolderNode"] = field(default_factory=dict)

    @property
    def risk_level(self) -> str:
        if self.wasted_bytes >= 100 * 1024 * 1024:
            return "high"
        elif self.wasted_bytes >= 10 * 1024 * 1024:
            return "medium"
        elif self.wasted_bytes > 0:
            return "low"
        return "clean"


@dataclass
class FolderStats:
    """文件夹统计树的根节点和辅助信息。"""
    root: FolderNode
    total_folders: int = 0
    total_duplicate_files: int = 0
    total_wasted_bytes: int = 0
    top_offenders: List[FolderNode] = field(default_factory=list)


@dataclass
class AnalysisResult:
    """分析模块的完整输出。"""
    total_files: int
    total_bytes: int
    duplicate_groups: List[DuplicateGroup]
    suspected_fragments: List[SuspectedFragmentGroup]
    folder_stats: Optional[FolderStats] = None

    @property
    def duplicate_files_count(self) -> int:
        return sum(len(g.files) for g in self.duplicate_groups)

    @property
    def wasted_bytes(self) -> int:
        return sum(g.wasted_bytes for g in self.duplicate_groups)
