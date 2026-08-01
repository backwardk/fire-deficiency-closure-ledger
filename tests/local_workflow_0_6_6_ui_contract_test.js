// 0.6.6：待复查证据失效时必须给本机工程师可操作的下一步，不能显示必然失败的通过按钮。
const fs = require("fs");
const path = require("path");
const root = path.resolve(__dirname, "..");
const appJs = [
  path.join(root, "static", "app.js"),
  path.join(root, "static", "features", "dashboard.js"),
  path.join(root, "static", "features", "import-preview.js"),
].map((file) => fs.readFileSync(file, "utf8")).join("\n");
const backend = fs.readFileSync(path.join(root, "app.py"), "utf8");

function expect(fragment, message) {
  if (!appJs.includes(fragment)) throw new Error(message);
}

expect('if (evidence.can_submit_review) {', "待复查通过按钮必须受证据条件控制");
expect('actions.push(["approve", "复查通过并结案", "success"]);', "缺少正常复查通过入口");
expect('blockerAction = "note";', "工程师证据失效时必须能直接定位驳回原因");
expect('填写驳回原因', "工程师证据失效时缺少明确下一步按钮");
expect('记录退回整改中后可补充资料', "工程师证据失效时缺少可执行流程说明");
expect('blockerAction = "photo";', "管理员证据失效时应保留补充整改照片入口");
if (!backend.includes("页面不显示已关闭记录的强制关闭")) throw new Error("服务端缺少重复强制关闭保护说明");
if (appJs.includes("整改证据已缺失或无效。请补充资料，或驳回整改。")) {
  throw new Error("仍保留无效的通用补充资料提示");
}
console.log("LOCAL_WORKFLOW_UI_0_6_6_OK");
