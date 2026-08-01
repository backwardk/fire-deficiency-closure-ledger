// 0.6.9：台账效率静态契约，防止筛选摘要、当前页选择和逐格编辑离开保护被后续修改遗漏。
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "static", "index.html"), "utf8");
const app = fs.readFileSync(path.join(root, "static", "app.js"), "utf8");
const efficiency = fs.readFileSync(path.join(root, "static", "efficiency.js"), "utf8");
const grid = fs.readFileSync(path.join(root, "static", "grid-edit.js"), "utf8");
const css = fs.readFileSync(path.join(root, "static", "theme-purple-enterprise.css"), "utf8");

function expect(token, source, label) {
  if (!source.includes(token)) throw new Error(`缺少${label}：${token}`);
}

expect('id="ledgerFilterSummary"', html, "筛选摘要容器");
expect('data-clear-ledger-filter', efficiency, "逐项清除筛选入口");
expect('function renderLedgerFilterSummary', efficiency, "筛选摘要渲染");
expect('contractor_name', efficiency, "包商筛选记忆");
expect('sort_direction', efficiency, "排序方向记忆");
expect('preserveDefectWorkspaceForReturn', app, "详情保存返回工作区");
expect('selectionPage', app, "当前页选择归属");
expect('已切换列表页，已清除上一页的选择。', app, "跨页选择清理提示");
expect('id="gridLeaveDialog"', html, "逐格编辑离开窗口");
expect('id="saveGridEditBeforeLeave"', html, "检查并保存入口");
expect('id="discardGridEdit"', html, "放弃草稿入口");
expect('id="stayGridEdit"', html, "继续编辑入口");
expect('function openGridLeaveDialog', grid, "逐格编辑离开保护");
expect('检查并保存', html, "逐格编辑保存动作");
if (grid.includes('window.confirm("当前修改尚未保存')) throw new Error("逐格编辑仍使用浏览器原生确认框。");
expect('.ledger-filter-summary', css, "筛选摘要样式");
expect('.grid-leave-dialog', css, "逐格编辑离开窗口样式");
console.log("LEDGER_EFFICIENCY_0_6_9_CONTRACT_OK");
