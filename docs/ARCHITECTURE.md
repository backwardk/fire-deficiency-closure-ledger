# 架构

- `app.py`：启动、鉴权、路由装配与数据库事务。
- `missing_summary/`：运行环境、安全、数据库、包商往返、总览与台账查询业务模块。
- `importers/`：Excel 与 PPT 解析。
- `static/features/`：总览与导入预览页面逻辑。
- `static/styles/`：布局、通用组件、页面样式。
- `tests/`：离线回归与真实浏览器验证。

架构是模块化单体：单台电脑一套 SQLite 数据，后续多人版应迁移至内网服务与 PostgreSQL，而不是共享本地数据库文件。
