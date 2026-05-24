"""
命令行入口：串联扫描 → 分析 → 报告三个模块，并支持启动 Web 可视化。

用法示例:
    dedup-tool /path/to/nas
    dedup-tool /path/to/nas --format json --output report.json
    dedup-tool /path/to/nas --web                          # 扫描后启动 Web
    dedup-tool --web-only report.json                      # 直接从报告启动 Web
    dedup-tool /path/to/nas --threshold 0.8 --no-progress
"""

import argparse
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

from .analyzer import DEFAULT_NAME_SIMILARITY_THRESHOLD, analyze
from .report import write_report
from .scanner import scan_directory


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dedup-tool",
        description="NAS 重复文件与疑似碎片分析工具",
    )
    parser.add_argument(
        "directory",
        type=Path,
        nargs="?",
        help="待扫描的根目录",
    )
    parser.add_argument(
        "--format", "-f",
        choices=["text", "json"],
        default="text",
        help="报告输出格式 (默认: text)",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=None,
        help="将报告写入文件（默认输出到 stdout）",
    )
    parser.add_argument(
        "--threshold", "-t",
        type=float,
        default=DEFAULT_NAME_SIMILARITY_THRESHOLD,
        help=f"文件名相似度阈值 0~1 (默认: {DEFAULT_NAME_SIMILARITY_THRESHOLD})",
    )
    parser.add_argument(
        "--follow-symlinks",
        action="store_true",
        help="跟随符号链接",
    )
    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="不显示扫描进度",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="分析后启动 Web 可视化界面",
    )
    parser.add_argument(
        "--web-only",
        type=Path,
        metavar="REPORT_JSON",
        help="直接从已有 JSON 报告启动 Web 界面（无需扫描）",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Web 服务器监听地址 (默认: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5000,
        help="Web 服务器监听端口 (默认: 5000)",
    )
    return parser


def _make_progress_bar(show: bool):
    """返回一个进度回调函数。"""
    if not show:
        return None

    def _progress(current: Path, done: int, total: int) -> None:
        pct = done / total * 100 if total > 0 else 0
        bar_len = 30
        filled = int(bar_len * done / total) if total > 0 else 0
        bar = "█" * filled + "░" * (bar_len - filled)
        sys.stderr.write(f"\r  [{bar}] {done}/{total} ({pct:.0f}%)  {current.name[:40]:<40}")
        sys.stderr.flush()
        if done == total:
            sys.stderr.write("\n")

    return _progress


def _run_scan_and_analyze(args) -> "AnalysisResult":
    """执行扫描和分析流程，返回 AnalysisResult。"""
    from .models import AnalysisResult

    root: Path = args.directory
    if not root.exists():
        print(f"错误: 目录不存在: {root}", file=sys.stderr)
        sys.exit(1)
    if not root.is_dir():
        print(f"错误: 路径不是目录: {root}", file=sys.stderr)
        sys.exit(1)

    progress_cb = _make_progress_bar(not args.no_progress)

    if progress_cb:
        print(f"扫描目录: {root}", file=sys.stderr)
    files = scan_directory(
        root,
        progress_callback=progress_cb,
        follow_symlinks=args.follow_symlinks,
    )

    if progress_cb:
        print(f"分析中... (共 {len(files)} 个文件)", file=sys.stderr)
    result = analyze(files, name_similarity_threshold=args.threshold, scan_root=root)

    if not args.web:
        report = write_report(result, output_path=args.output, fmt=args.format)
        if not args.output:
            print(report)
        else:
            print(f"报告已写入: {args.output}", file=sys.stderr)

    return result


def _launch_web(report_path: Path, host: str, port: int):
    """启动 Flask Web 服务器。"""
    try:
        from dedup_tool.web import create_app
    except ImportError as e:
        print(f"错误: 无法导入 Web 模块: {e}", file=sys.stderr)
        print("请安装 Flask: pip install flask", file=sys.stderr)
        sys.exit(1)

    app = create_app(report_path if report_path.exists() else None)
    print(f"Web 服务器已启动: http://{host}:{port}", file=sys.stderr)
    print("按 Ctrl+C 停止", file=sys.stderr)
    app.run(host=host, port=port, debug=False)


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.web_only:
        _launch_web(args.web_only, args.host, args.port)
        return 0

    if not args.directory:
        parser.print_help()
        return 1

    result = _run_scan_and_analyze(args)

    if args.web:
        import json as _json
        from .report import generate_json_report

        report_json = generate_json_report(result)
        tmp = Path(tempfile.mkdtemp()) / "dedup_report.json"
        tmp.write_text(report_json, encoding="utf-8")
        print(f"报告已缓存: {tmp}", file=sys.stderr)
        _launch_web(tmp, args.host, args.port)

    return 0


if __name__ == "__main__":
    sys.exit(main())
