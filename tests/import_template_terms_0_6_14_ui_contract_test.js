// 0.6.14 管理员样表和规范词前端静态契约。
const fs = require("fs");
const html = fs.readFileSync("static/index.html", "utf8");
const js = ["app.js", "dashboard.js", "import-preview.js"].map((name) => fs.readFileSync(`static/${name === "app.js" ? name : `features/${name}`}`, "utf8")).join("\n");
for (const token of ["importTemplate", "importTemplateForm", "defectTermForm", "detailTerm", "importTemplateList"]) {
  if (!html.includes(token)) throw new Error(`缺少 0.6.14 页面入口：${token}`);
}
for (const token of ["/api/import-templates", "/api/admin/defect-terms", "confirmDetailTerm", "template_mapping_matched"]) {
  if (!js.includes(token)) throw new Error(`缺少 0.6.14 前端契约：${token}`);
}
console.log("import_template_terms_0_6_14_ui_contract_test: PASS");
