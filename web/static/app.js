/* NAS 去重分析 - 前端交互逻辑 */

let currentData = null;

const $ = (id) => document.getElementById(id);

function showToast(msg, type = "") {
  const toast = $("toast");
  toast.textContent = msg;
  toast.className = `toast ${type}`;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 3000);
}

function showLoading(show) {
  $("loading").classList.toggle("hidden", !show);
}

function formatSize(bytes) {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return (bytes / Math.pow(1024, i)).toFixed(2) + " " + units[i];
}

function riskClass(level) {
  return `risk-${level}`;
}

async function loadData() {
  showLoading(true);
  try {
    const resp = await fetch("/api/data");
    if (!resp.ok) throw new Error("数据尚未加载");
    currentData = await resp.json();
    renderAll();
  } catch (e) {
    showToast(e.message, "error");
  } finally {
    showLoading(false);
  }
}

function renderAll() {
  if (!currentData) return;
  renderSummary();
  renderOffenders();
  renderTree();
  $("summary").classList.remove("hidden");
  $("offenders").classList.remove("hidden");
  $("tree-section").classList.remove("hidden");
}

function renderSummary() {
  const s = currentData.summary;
  $("totalFiles").textContent = s.total_files;
  $("totalSize").textContent = s.total_size_human || formatSize(s.total_bytes);
  $("dupGroups").textContent = s.duplicate_groups_count;
  $("dupFiles").textContent = s.duplicate_files_count;
  $("wasted").textContent = s.wasted_bytes_human || formatSize(s.wasted_bytes);
  $("fragments").textContent = s.suspected_fragments_count;
}

function renderOffenders() {
  const tbody = $("offendersTable").querySelector("tbody");
  tbody.innerHTML = "";
  const offenders = currentData.folder_stats?.top_offenders || [];
  if (offenders.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:#888">无重复文件</td></tr>';
    return;
  }
  offenders.forEach((n, i) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${i + 1}</td>
      <td class="file-path">${n.path}</td>
      <td>${n.duplicate_files}</td>
      <td>${n.wasted_bytes_human || formatSize(n.wasted_bytes)}</td>
      <td class="${riskClass(n.risk_level)}">${n.risk_level.toUpperCase()}</td>
    `;
    tbody.appendChild(tr);
  });
}

function renderTree() {
  const container = $("tree");
  container.innerHTML = "";
  if (!currentData.folder_stats?.tree) return;
  container.appendChild(buildTreeNode(currentData.folder_stats.tree, true));
}

function buildTreeNode(node, isRoot = false) {
  const wrap = document.createElement("div");
  wrap.className = `tree-node ${isRoot ? "root" : ""}`;

  const item = document.createElement("div");
  item.className = `tree-item folder ${riskClass(node.risk_level)}`;

  const icon = document.createElement("span");
  icon.className = "icon";
  icon.textContent = Object.keys(node.children || {}).length > 0 ? "📁" : "📂";
  item.appendChild(icon);

  const name = document.createElement("span");
  name.textContent = isRoot ? `📂 ${node.path}` : node.name;
  item.appendChild(name);

  if (node.duplicate_files > 0) {
    const badge = document.createElement("span");
    badge.className = "dup-count";
    badge.textContent = `${node.duplicate_files} 重复`;
    item.appendChild(badge);
  }

  if (node.wasted_bytes > 0) {
    const w = document.createElement("span");
    w.className = "wasted";
    w.textContent = node.wasted_bytes_human || formatSize(node.wasted_bytes);
    item.appendChild(w);
  }

  const meta = document.createElement("span");
  meta.className = "meta";
  meta.textContent = `${node.total_files || 0} 文件`;
  item.appendChild(meta);

  const details = document.createElement("div");
  details.className = "tree-details";

  if (node.duplicate_groups && node.duplicate_groups.length > 0) {
    const h = document.createElement("h4");
    h.textContent = `重复组 (${node.duplicate_groups.length})`;
    details.appendChild(h);
    const ul = document.createElement("ul");
    node.duplicate_groups.forEach((g, i) => {
      const li = document.createElement("li");
      li.innerHTML = `<strong>组 #${i + 1}</strong> — ${g.file_count} 个文件, 单文件 ${formatSize(g.file_size)}`;
      const fileList = document.createElement("ul");
      g.files.forEach(f => {
        const fl = document.createElement("li");
        fl.className = "file-path";
        fl.textContent = f;
        fileList.appendChild(fl);
      });
      li.appendChild(fileList);
      ul.appendChild(li);
    });
    details.appendChild(ul);
  }

  if (node.trash_suggestions && node.trash_suggestions.length > 0) {
    const h = document.createElement("h4");
    h.textContent = `回收站建议 (${node.trash_suggestions.length})`;
    details.appendChild(h);
    const ul = document.createElement("ul");
    node.trash_suggestions.forEach((s, i) => {
      const li = document.createElement("li");
      li.innerHTML = `<strong>建议 #${i + 1}</strong> — 可释放 ${s.reclaimable_bytes_human || formatSize(s.reclaimable_bytes)}`;
      const fileList = document.createElement("ul");
      const keepLi = document.createElement("li");
      keepLi.innerHTML = `<span class="keep">✓ 保留:</span> <span class="file-path">${s.keep_file}</span>`;
      fileList.appendChild(keepLi);
      s.trash_files.forEach(tf => {
        const tl = document.createElement("li");
        tl.innerHTML = `<span class="trash">🗑 移至回收站:</span> <span class="file-path">${tf}</span>`;
        fileList.appendChild(tl);
      });
      li.appendChild(fileList);
      ul.appendChild(li);
    });
    details.appendChild(ul);
  }

  item.addEventListener("click", (e) => {
    e.stopPropagation();
    details.classList.toggle("open");
  });

  wrap.appendChild(item);
  if (details.innerHTML.trim()) wrap.appendChild(details);

  if (node.children) {
    Object.values(node.children).forEach(child => {
      wrap.appendChild(buildTreeNode(child, false));
    });
  }

  return wrap;
}

async function scanDirectory() {
  const path = $("scanPath").value.trim();
  if (!path) {
    showToast("请输入扫描路径", "error");
    return;
  }
  showLoading(true);
  try {
    const resp = await fetch("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ directory: path }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "扫描失败");
    showToast(`扫描完成: ${data.total_files} 个文件`, "success");
    await loadData();
  } catch (e) {
    showToast(e.message, "error");
  } finally {
    showLoading(false);
  }
}

async function generateScript() {
  const shell = $("shellSelect").value;
  showLoading(true);
  try {
    const resp = await fetch(`/api/script?shell=${shell}`, { method: "POST" });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "脚本生成失败");
    $("scriptOutput").textContent = data.script;
    $("script-section").classList.remove("hidden");
    showToast("脚本已生成", "success");
  } catch (e) {
    showToast(e.message, "error");
  } finally {
    showLoading(false);
  }
}

function downloadScript() {
  const script = $("scriptOutput").textContent;
  if (!script) return;
  const shell = $("shellSelect").value;
  const ext = shell === "powershell" ? "ps1" : "sh";
  const blob = new Blob([script], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `nas_trash_script.${ext}`;
  a.click();
  URL.revokeObjectURL(url);
}

function loadReportFile(file) {
  const reader = new FileReader();
  reader.onload = (e) => {
    try {
      currentData = JSON.parse(e.target.result);
      renderAll();
      showToast("报告已加载", "success");
    } catch (err) {
      showToast("JSON 解析失败: " + err.message, "error");
    }
  };
  reader.readAsText(file);
}

/* 事件绑定 */
$("scanBtn").addEventListener("click", scanDirectory);
$("scriptBtn").addEventListener("click", generateScript);
$("downloadScriptBtn").addEventListener("click", downloadScript);
$("shellSelect").addEventListener("change", () => { if (currentData) generateScript(); });

$("loadBtn").addEventListener("click", () => $("fileInput").click());
$("fileInput").addEventListener("change", (e) => {
  if (e.target.files[0]) loadReportFile(e.target.files[0]);
});

$("scanPath").addEventListener("keypress", (e) => {
  if (e.key === "Enter") scanDirectory();
});

/* 页面加载时尝试获取数据 */
window.addEventListener("DOMContentLoaded", () => {
  loadData();
});
