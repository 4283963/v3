"""
Flask Web 应用：提供 NAS 去重分析结果的可视化界面。

功能:
  GET /              — 首页：树状图展示重复文件分布
  GET /api/data     — 返回分析结果的 JSON 数据
  GET /api/script   — 生成回收站预处理脚本

使用方式:
  dedup-tool /path/to/nas --web        # 扫描后启动 Web 服务器
  或
  python3 -m dedup_tool.web /path/to/report.json  # 从已有报告启动
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Optional

from .analyzer import analyze, generate_trash_script
from .report import generate_json_report
from .scanner import scan_directory

try:
    from flask import Flask, jsonify, render_template, request, send_file
except ImportError:
    print("错误: 请先安装 Flask: pip install flask", file=sys.stderr)
    sys.exit(1)


def create_app(report_path: Optional[Path] = None) -> Flask:
    """创建 Flask 应用。

    如果提供了 report_path，则从已有 JSON 报告文件加载数据；
    否则返回一个空的应用（数据通过 /api/scan 接口在后续加载数据。
    """
    app = Flask(
    __name__,
    template_folder=str(Path(__file__).parent.parent / "web" / "templates"),
    static_folder=str(Path(__file__).parent.parent / "web" / "static"),
)

    _data_store: dict = {}

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/data")
    def api_data():
        if not _data_store:
            return jsonify({"error": "数据尚未加载，请先扫描或加载报告文件。"}), 404
        return jsonify(_data_store)

    @app.route("/api/script", methods=["POST"])
    def api_script():
        shell_type = request.args.get("shell", "bash")
        if not _data_store:
            return jsonify({"error": "数据尚未加载"}), 404

        from .models import (
            AnalysisResult,
            DuplicateGroup,
            FileInfo,
            FolderNode,
            FolderStats,
            SuspectedFragmentGroup,
            TrashSuggestion,
        )

        dup_groups = []
        for g in _data_store.get("duplicate_groups", []):
            files = [
                FileInfo(
                    path=Path(f["path"]),
                    size=f["size"],
                    md5=f.get("md5", ""),
                    sha256=g["hash"],
                )
                for f in g["files"]
            ]
            dup_groups.append(DuplicateGroup(hash_value=g["hash"], files=files))

        fragments = []
        for g in _data_store.get("suspected_fragments", []):
            files = [
                FileInfo(
                    path=Path(f["path"]),
                    size=f["size"],
                    md5="",
                    sha256=f.get("sha256", ""),
                )
                for f in g["files"]
            ]
            fragments.append(
                SuspectedFragmentGroup(
                    representative=g["representative"],
                    similarity=g["similarity"],
                    files=files,
                )
            )

        result = AnalysisResult(
            total_files=_data_store["summary"]["total_files"],
            total_bytes=_data_store["summary"]["total_bytes"],
            duplicate_groups=dup_groups,
            suspected_fragments=fragments,
        )

        script = generate_trash_script(result, shell=shell_type)
        return jsonify({"script": script, "shell": shell_type})

    @app.route("/api/scan", methods=["POST"])
    def api_scan():
        directory = request.json.get("directory") if request.json else None
        if not directory:
            return jsonify({"error": "缺少 directory 参数"}), 400
        from pathlib import Path as P
        root = P(directory)
        if not root.exists() or not root.is_dir():
            return jsonify({"error": f"目录不存在: {directory}"}), 400

        files = scan_directory(root)
        result = analyze(files, scan_root=root)
        report_json = generate_json_report(result)
        parsed = json.loads(report_json)
        _data_store.clear()
        _data_store.update(parsed)
        return jsonify({"status": "ok", "total_files": result.total_files})

    if report_path and report_path.exists():
        with open(report_path, "r", encoding="utf-8") as f:
            _data_store.update(json.load(f))

    return app


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dedup-web",
        description="NAS 去重分析 Web 可视化",
    )
    parser.add_argument(
        "report",
        type=Path,
        nargs="?",
        help="JSON 报告文件路径（可选，留空则需要通过 API 扫描）",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="监听地址 (默认: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5000,
        help="监听端口 (默认: 5000)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="调试模式",
    )
    args = parser.parse_args(argv)

    app = create_app(args.report)
    print(f"启动 Web 服务器: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=args.debug)
    return 0


if __name__ == "__main__":
    sys.exit(main())
