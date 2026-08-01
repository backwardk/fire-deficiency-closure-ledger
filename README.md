# 消防缺失闭环台账

面向厂建阶段消防工程的离线缺失管理工具。它采用本机 EXE、WebView2/浏览器回退、SQLite 与 `127.0.0.1`，不依赖云端服务、CDN 或外部 API。

## 主要能力

- Excel、CSV、XLSM 与 PPT 的保守识别导入，支持人工修正和照片预览。
- 包商表格往返：登记缺失、导入整改资料、工程师复查、关闭销项。
- 台账筛选、排序、批量安全作废、审计、备份迁移与周度趋势分析。
- 单人本机优先；不支持将 SQLite 放在共享盘供多人同时操作。

## 本地运行

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python app.py
```

生产交付请使用 PyInstaller 构建，启动后默认仅监听 `127.0.0.1`。

## 安全边界

- 请勿提交真实台账、照片、备份、迁移包、密钥或数字证书。
- 公档/NAS 仅适合存放发布包或受控备份，不能作为多人共享 SQLite 数据库。
- 公司内网 AI 仅应作为管理员启用的只读辅助，不能自动修改、复查或结案。

## 作者

蒋荞宇 / Orion Jiang。AI 协作：OpenAI GPT-5.6 Sol。

本仓库暂未附带开源许可证；使用、复制或再发布前请先联系作者确认授权。
