"""
报告模块：将分析结果格式化为可读报告输出。

支持两种输出格式：
  - text: 控制台友好的文本报告
  - json: 机器可读的 JSON 报告（含 folder_stats 树状结构）
"""

import json
from pathlib import Path
from typing import Optional

from .models import (
    AnalysisResult,
    DuplicateGroup,
    FolderNode,
    FolderStats,
    SuspectedFragmentGroup,
    TrashSuggestion,
)


def _format_size(num_bytes: int) -> str:
    """将字节数格式化为人类可读的大小。"""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num_bytes) < 1024.0:
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.2f} PB"


def _format_duplicate_group(group: DuplicateGroup, index: int) -> str:
    lines = [
        f"  【重复组 #{index}】 "
        f"文件数: {len(group.files)} | "
        f"单文件大小: {_format_size(group.files[0].size)} | "
        f"可释放空间: {_format_size(group.wasted_bytes)}",
        f"  哈希 (SHA256): {group.hash_value}",
    ]
    for i, f in enumerate(group.files, 1):
        lines.append(f"    {i}. {f.path}")
    return "\n".join(lines)


def _format_fragment_group(group: SuspectedFragmentGroup, index: int) -> str:
    lines = [
        f"  【疑似碎片 #{index}】 "
        f"代表文件名: \"{group.representative}\" | "
        f"平均相似度: {group.similarity:.2%} | "
        f"文件数: {len(group.files)}",
    ]
    for i, f in enumerate(group.files, 1):
        lines.append(f"    {i}. {f.path}  [{_format_size(f.size)}]")
    return "\n".join(lines)


def _format_folder_summary(stats: FolderStats) -> list[str]:
    """生成文件夹重灾区摘要（文本报告用）。"""
    lines = ["--- 文件夹重灾区 TOP 10 ---"]
    if not stats.top_offenders:
        lines.append("  无重复文件。")
        return lines

    for i, node in enumerate(stats.top_offenders, 1):
        lines.append(
            f"  #{i} {node.path} | "
            f"重复: {node.duplicate_files} 个 | "
            f"可释放: {_format_size(node.wasted_bytes)} | "
            f"风险: {node.risk_level.upper()}"
        )
    return lines


def generate_text_report(result: AnalysisResult) -> str:
    """生成控制台可读的文本报告。"""
    sections: list[str] = []

    sections.append("=" * 60)
    sections.append("  NAS 文件去重分析报告")
    sections.append("=" * 60)
    sections.append("")

    sections.append("--- 概览 ---")
    sections.append(f"  总文件数:       {result.total_files}")
    sections.append(f"  总大小:         {_format_size(result.total_bytes)}")
    sections.append(f"  重复文件组数:   {len(result.duplicate_groups)}")
    sections.append(f"  重复文件总数:   {result.duplicate_files_count}")
    sections.append(f"  可释放空间:     {_format_size(result.wasted_bytes)}")
    sections.append(f"  疑似碎片组数:   {len(result.suspected_fragments)}")
    sections.append("")

    if result.folder_stats:
        sections.extend(_format_folder_summary(result.folder_stats))
        sections.append("")

    if result.duplicate_groups:
        sections.append("--- 完全重复文件 ---")
        for i, group in enumerate(result.duplicate_groups, 1):
            sections.append(_format_duplicate_group(group, i))
            sections.append("")
    else:
        sections.append("--- 完全重复文件 ---")
        sections.append("  未发现完全重复的文件。")
        sections.append("")

    if result.suspected_fragments:
        sections.append("--- 疑似碎片（文件名相似、内容不同） ---")
        for i, group in enumerate(result.suspected_fragments, 1):
            sections.append(_format_fragment_group(group, i))
            sections.append("")
    else:
        sections.append("--- 疑似碎片 ---")
        sections.append("  未发现疑似碎片。")
        sections.append("")

    sections.append("=" * 60)
    return "\n".join(sections)


def _folder_node_to_dict(node: FolderNode) -> dict:
    """将文件夹节点转换为可序列化的字典。"""
    return {
        "path": node.path,
        "name": node.name,
        "total_files": node.total_files,
        "duplicate_files": node.duplicate_files,
        "wasted_bytes": node.wasted_bytes,
        "wasted_bytes_human": _format_size(node.wasted_bytes),
        "risk_level": node.risk_level,
        "duplicate_groups": node.duplicate_groups,
        "trash_suggestions": [
            {
                "keep_file": s.keep_file,
                "trash_files": s.trash_files,
                "single_size": s.single_size,
                "reclaimable_bytes": s.reclaimable_bytes,
                "reclaimable_bytes_human": _format_size(s.reclaimable_bytes),
            }
            for s in node.trash_suggestions
        ],
        "children": {k: _folder_node_to_dict(v) for k, v in node.children.items()},
    }


def _folder_stats_to_dict(stats: FolderStats) -> dict:
    """将文件夹统计转换为可序列化的字典。"""
    return {
        "total_folders": stats.total_folders,
        "total_duplicate_files": stats.total_duplicate_files,
        "total_wasted_bytes": stats.total_wasted_bytes,
        "total_wasted_bytes_human": _format_size(stats.total_wasted_bytes),
        "top_offenders": [
            {
                "path": n.path,
                "name": n.name,
                "duplicate_files": n.duplicate_files,
                "wasted_bytes": n.wasted_bytes,
                "wasted_bytes_human": _format_size(n.wasted_bytes),
                "risk_level": n.risk_level,
            }
            for n in stats.top_offenders
        ],
        "tree": _folder_node_to_dict(stats.root),
    }


def generate_json_report(result: AnalysisResult) -> str:
    """生成 JSON 格式的分析报告（含 folder_stats 树状结构）。"""
    data: dict = {
        "summary": {
            "total_files": result.total_files,
            "total_bytes": result.total_bytes,
            "total_size_human": _format_size(result.total_bytes),
            "duplicate_groups_count": len(result.duplicate_groups),
            "duplicate_files_count": result.duplicate_files_count,
            "wasted_bytes": result.wasted_bytes,
            "wasted_bytes_human": _format_size(result.wasted_bytes),
            "suspected_fragments_count": len(result.suspected_fragments),
        },
        "duplicate_groups": [
            {
                "hash": g.hash_value,
                "file_count": len(g.files),
                "file_size": g.files[0].size,
                "wasted_bytes": g.wasted_bytes,
                "files": [
                    {"path": str(f.path), "size": f.size, "md5": f.md5}
                    for f in g.files
                ],
            }
            for g in result.duplicate_groups
        ],
        "suspected_fragments": [
            {
                "representative": g.representative,
                "similarity": round(g.similarity, 4),
                "file_count": len(g.files),
                "files": [
                    {"path": str(f.path), "size": f.size, "sha256": f.sha256}
                    for f in g.files
                ],
            }
            for g in result.suspected_fragments
        ],
    }

    if result.folder_stats:
        data["folder_stats"] = _folder_stats_to_dict(result.folder_stats)

    return json.dumps(data, ensure_ascii=False, indent=2)


def write_report(
    result: AnalysisResult,
    output_path: Optional[Path] = None,
    fmt: str = "text",
) -> str:
    """
    生成并可选地写入报告。

    参数:
        result: 分析结果
        output_path: 可选的输出文件路径，None 则只返回字符串
        fmt: 输出格式，"text" 或 "json"

    返回:
        报告内容字符串
    """
    if fmt == "json":
        content = generate_json_report(result)
    else:
        content = generate_text_report(result)

    if output_path:
        output_path.write_text(content, encoding="utf-8")

    return content
