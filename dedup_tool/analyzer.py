"""
分析模块：基于扫描结果识别完全重复文件和疑似碎片。

只消费 `FileInfo` 数据，输出结构化的分析结果。
与扫描模块完全解耦——不涉及文件 I/O。

加速策略：
  利用 FileInfo 中的 head_hash 做预分组。只有大小相同、头部哈希相同
  的文件才进入精确 SHA256 比对，大幅减少两两比较次数。

新增功能：
  - 按文件夹聚合重复文件，构建 FolderNode 树状结构
  - 生成 TrashSuggestion 回收站建议（保留原件，其余移至回收站）
  - 生成可执行的 Shell/PowerShell 预处理脚本
"""

from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .models import (
    AnalysisResult,
    DuplicateGroup,
    FileInfo,
    FolderNode,
    FolderStats,
    SuspectedFragmentGroup,
    TrashSuggestion,
)

DEFAULT_NAME_SIMILARITY_THRESHOLD = 0.7


def _find_duplicates(files: List[FileInfo]) -> List[DuplicateGroup]:
    """
    找出内容完全相同的文件。

    两阶段策略：
      1. 按 (size, head_hash) 预分组，快速排除不可能重复的文件
      2. 在每个预分组内按 SHA256 精确比对

    对于只有单个文件的预分组（唯一文件），直接跳过。
    """
    pre_groups: Dict[Tuple[int, str], List[FileInfo]] = defaultdict(list)
    for fi in files:
        if fi.head_hash is not None and fi.md5:
            pre_groups[(fi.size, fi.head_hash)].append(fi)
        else:
            if fi.sha256:
                pre_groups[(fi.size, fi.sha256)].append(fi)

    result: List[DuplicateGroup] = []

    for key, members in pre_groups.items():
        if len(members) < 2:
            continue

        exact_groups: Dict[str, List[FileInfo]] = defaultdict(list)
        for fi in members:
            exact_groups[fi.sha256].append(fi)

        for hash_value, exact_members in exact_groups.items():
            if len(exact_members) > 1:
                result.append(DuplicateGroup(
                    hash_value=hash_value,
                    files=sorted(exact_members, key=lambda f: str(f.path)),
                ))

    result.sort(key=lambda g: g.wasted_bytes, reverse=True)
    return result


def _name_similarity(a: str, b: str) -> float:
    """计算两个文件名的相似度（0~1）。"""
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


class _UnionFind:
    """并查集：用于将相似文件名的文件聚类。"""

    def __init__(self, n: int):
        self._parent = list(range(n))
        self._rank = [0] * n

    def find(self, x: int) -> int:
        while self._parent[x] != x:
            self._parent[x] = self._parent[self._parent[x]]
            x = self._parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self._rank[ra] < self._rank[rb]:
            ra, rb = rb, ra
        self._parent[rb] = ra
        if self._rank[ra] == self._rank[rb]:
            self._rank[ra] += 1


def _cluster_by_name_similarity(
    files: List[FileInfo],
    threshold: float,
) -> List[List[int]]:
    """
    基于文件名相似度将文件聚类。

    使用并查集：两两比较，超过阈值则合并到同一组。
    """
    n = len(files)
    if n < 2:
        return []

    uf = _UnionFind(n)

    for i in range(n):
        for j in range(i + 1, n):
            sim = _name_similarity(files[i].name, files[j].name)
            if sim >= threshold:
                uf.union(i, j)

    clusters: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        clusters[uf.find(i)].append(i)

    return [v for v in clusters.values() if len(v) >= 2]


def _find_suspected_fragments(
    files: List[FileInfo],
    threshold: float = DEFAULT_NAME_SIMILARITY_THRESHOLD,
) -> List[SuspectedFragmentGroup]:
    """
    找出疑似碎片：文件名相似但内容不同（哈希不同）的文件组。

    同时排除那些已经是"完全重复"的文件组，
    因为它们的内容是相同的，不属于碎片。
    """
    if len(files) < 2:
        return []

    clusters = _cluster_by_name_similarity(files, threshold)

    duplicate_hashes: Set[str] = set()
    for dup in _find_duplicates(files):
        duplicate_hashes.add(dup.hash_value)

    result: List[SuspectedFragmentGroup] = []

    for indices in clusters:
        group_files = [files[i] for i in indices]

        distinct_hashes = {fi.sha256 for fi in group_files}

        if len(distinct_hashes) < 2:
            continue

        if any(h in duplicate_hashes for h in distinct_hashes):
            pass

        avg_sim = 0.0
        count = 0
        for i in range(len(group_files)):
            for j in range(i + 1, len(group_files)):
                avg_sim += _name_similarity(group_files[i].name, group_files[j].name)
                count += 1
        avg_sim = avg_sim / count if count > 0 else 0.0

        representative = max(group_files, key=lambda f: len(f.name)).name

        result.append(SuspectedFragmentGroup(
            representative=representative,
            similarity=avg_sim,
            files=sorted(group_files, key=lambda f: str(f.path)),
        ))

    result.sort(key=lambda g: g.similarity, reverse=True)
    return result


def _get_or_create_node(tree: FolderNode, folder_path: Path, root_path: Path) -> FolderNode:
    """在树中获取或创建文件夹节点。"""
    try:
        rel = folder_path.relative_to(root_path)
    except ValueError:
        return tree

    node = tree
    for part in rel.parts:
        if part not in node.children:
            child_path = root_path / Path(*rel.parts[:rel.parts.index(part) + 1])
            node.children[part] = FolderNode(
                path=str(child_path),
                name=part,
            )
        node = node.children[part]
    return node


def _pick_keeper(files: List[FileInfo]) -> FileInfo:
    """
    从重复组中挑选"保留文件"。

    策略：优先保留路径最短的（通常意味着更规范、更早创建的），
    如果路径长度相同，保留字母序靠前的。
    """
    return min(files, key=lambda f: (len(str(f.path)), str(f.path)))


def _generate_trash_suggestions(dup_groups: List[DuplicateGroup]) -> List[TrashSuggestion]:
    """为每个重复组生成回收站建议。"""
    suggestions: List[TrashSuggestion] = []
    for group in dup_groups:
        keeper = _pick_keeper(group.files)
        trash = [str(f.path) for f in group.files if f.path != keeper.path]
        if trash:
            suggestions.append(TrashSuggestion(
                keep_file=str(keeper.path),
                trash_files=trash,
                single_size=group.files[0].size,
                reclaimable_bytes=group.wasted_bytes,
            ))
    return suggestions


def _generate_trash_script(suggestions: List[TrashSuggestion], shell: str = "bash") -> str:
    """
    生成回收站预处理脚本。

    支持 bash 和 powershell 两种格式。
    策略：不是直接删除，而是移动到一个时间戳命名的回收站目录，
    方便用户确认后再清理。
    """
    if shell == "powershell":
        lines = [
            "# NAS 重复文件回收站脚本 (PowerShell)",
            "# 运行前请仔细审查保留文件列表！",
            "",
            '$trashDir = Join-Path $env:TEMP ("nas_trash_" + (Get-Date -Format "yyyyMMdd_HHmmss"))',
            "New-Item -ItemType Directory -Path $trashDir -Force | Out-Null",
            "Write-Host \"回收站目录: $trashDir\" -ForegroundColor Cyan",
            "",
        ]
        for i, s in enumerate(suggestions, 1):
            lines.append(f"# 组 #{i}: 保留 {s.keep_file}")
            lines.append(f"#   可释放: {s.reclaimable_bytes} 字节")
            for tf in s.trash_files:
                rel = Path(tf).name
                lines.append(f'Move-Item -Path "{tf}" -Destination "$trashDir\\{rel}" -Force')
            lines.append("")
        lines.append("Write-Host \"完成！请检查回收站目录后手动删除。\" -ForegroundColor Green")
        return "\n".join(lines)

    lines = [
        "#!/usr/bin/env bash",
        "# NAS 重复文件回收站脚本",
        "# 运行前请仔细审查保留文件列表！",
        "",
        'TRASH_DIR="$HOME/.nas_trash_$(date +%Y%m%d_%H%M%S)"',
        'mkdir -p "$TRASH_DIR"',
        'echo "回收站目录: $TRASH_DIR"',
        "",
    ]
    for i, s in enumerate(suggestions, 1):
        lines.append(f"# 组 #{i}: 保留 {s.keep_file}")
        lines.append(f"#   可释放: {s.reclaimable_bytes} 字节")
        for tf in s.trash_files:
            base = Path(tf).name
            lines.append(f'mv -v "{tf}" "$TRASH_DIR/{base}"')
        lines.append("")
    lines.append('echo "完成！请检查回收站目录后手动删除。"')
    return "\n".join(lines)


def _build_folder_tree(
    files: List[FileInfo],
    duplicate_groups: List[DuplicateGroup],
    root_path: Path,
) -> FolderStats:
    """
    构建文件夹统计树。

    按文件的父文件夹聚合，生成树状结构。
    每个文件夹节点记录：
      - total_files: 该文件夹下的文件总数
      - duplicate_files: 该文件夹下涉及的重复文件数
      - wasted_bytes: 该文件夹下可释放的重复空间
      - duplicate_groups: 具体的重复组信息
      - trash_suggestions: 回收站建议
    """
    root = FolderNode(path=str(root_path), name=root_path.name or root_path)

    file_to_folder: Dict[str, str] = {}
    for f in files:
        file_to_folder[str(f.path)] = str(f.path.parent)

    folder_file_counts: Dict[str, int] = defaultdict(int)
    for f in files:
        folder_file_counts[str(f.path.parent)] += 1

    all_trash = _generate_trash_suggestions(duplicate_groups)

    for group in duplicate_groups:
        for f in group.files:
            folder_path = str(f.path.parent)
            rel = Path(folder_path)
            node = _get_or_create_node(root, rel, root_path)
            node.total_files = folder_file_counts.get(folder_path, 0)
            node.duplicate_files += 1
            node.wasted_bytes += group.files[0].size

            group_info = {
                "hash": group.hash_value,
                "file_count": len(group.files),
                "file_size": group.files[0].size,
                "files": [str(x.path) for x in group.files],
            }
            if group_info not in node.duplicate_groups:
                node.duplicate_groups.append(group_info)

    folder_trash: Dict[str, List[TrashSuggestion]] = defaultdict(list)
    for s in all_trash:
        keep_folder = str(Path(s.keep_file).parent)
        folder_trash[keep_folder].append(s)
        for tf in s.trash_files:
            tf_folder = str(Path(tf).parent)
            if tf_folder != keep_folder:
                folder_trash[tf_folder].append(s)

    for folder_path, suggestions in folder_trash.items():
        node = _get_or_create_node(root, Path(folder_path), root_path)
        for s in suggestions:
            if s not in node.trash_suggestions:
                node.trash_suggestions.append(s)

    for folder_path, count in folder_file_counts.items():
        node = _get_or_create_node(root, Path(folder_path), root_path)
        if node.total_files == 0:
            node.total_files = count

    return FolderStats(
        root=root,
        total_folders=len(folder_file_counts),
        total_duplicate_files=sum(len(g.files) for g in duplicate_groups),
        total_wasted_bytes=sum(g.wasted_bytes for g in duplicate_groups),
    )


def _collect_all_nodes(root: FolderNode) -> List[FolderNode]:
    """收集树中所有节点（前序遍历）。"""
    result: List[FolderNode] = [root]
    for child in root.children.values():
        result.extend(_collect_all_nodes(child))
    return result


def analyze(
    files: List[FileInfo],
    name_similarity_threshold: float = DEFAULT_NAME_SIMILARITY_THRESHOLD,
    scan_root: Optional[Path] = None,
) -> AnalysisResult:
    """
    执行完整的分析流程。

    参数:
        files: 扫描模块产出的 FileInfo 列表
        name_similarity_threshold: 文件名相似度阈值（0~1）
        scan_root: 扫描根目录（用于构建文件夹树）；如果为 None 则从文件路径推断

    返回:
        AnalysisResult 分析结果（含 folder_stats）
    """
    total_files = len(files)
    total_bytes = sum(f.size for f in files)

    duplicates = _find_duplicates(files)
    fragments = _find_suspected_fragments(files, name_similarity_threshold)

    if scan_root is None and files:
        scan_root = files[0].path.parent

    folder_stats: Optional[FolderStats] = None
    if scan_root is not None:
        folder_stats = _build_folder_tree(files, duplicates, scan_root)
        all_nodes = _collect_all_nodes(folder_stats.root)
        offenders = [
            n for n in all_nodes
            if n.wasted_bytes > 0
        ]
        offenders.sort(key=lambda n: n.wasted_bytes, reverse=True)
        folder_stats.top_offenders = offenders[:10]

    return AnalysisResult(
        total_files=total_files,
        total_bytes=total_bytes,
        duplicate_groups=duplicates,
        suspected_fragments=fragments,
        folder_stats=folder_stats,
    )


def generate_trash_script(
    result: AnalysisResult,
    shell: str = "bash",
) -> str:
    """从分析结果生成回收站预处理脚本。"""
    all_suggestions: List[TrashSuggestion] = []
    if result.folder_stats:
        all_nodes = _collect_all_nodes(result.folder_stats.root)
        for node in all_nodes:
            all_suggestions.extend(node.trash_suggestions)
    else:
        all_suggestions = _generate_trash_suggestions(result.duplicate_groups)

    return _generate_trash_script(all_suggestions, shell)
