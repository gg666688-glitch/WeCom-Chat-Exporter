# 阶段 2 修复与验收报告（P2）

## 阶段结论

阶段 2 全部 P2 缺陷（`F-25` ~ `F-31`）已完成修复并通过全量 99 项单元测试（新增 `tests/test_stage2_regressions.py` 6 项专项测试），Tkinter `after` 定时回调泄漏数量从基准期的 3 次降至 0 次。

## 修复明细

- **F-25 状态机恢复（`wecom_bulk/projects.py`）**：`reconcile()` 在通过 `native_chat_user_entry` 恢复 `uncertain` 通知时，优先回填 `requestId`；当历史记录不携带 `requestId` 且回执文件已通过 `project_id`/`notification_id`/`batch_ids`/`token` 全字段校验时，允许安全转入 `processed`，避免卡死。
- **F-26 副屏弹窗定位（`wecom_bulk/ui.py`, `wecom_bulk/app.py`）**：新增 `monitor_work_area()` 通过 Win32 `MonitorFromWindow` + `GetMonitorInfoW` 读取当前显示器工作区，`center_window()` 与 `notify_in_background()` 均按所在显示器坐标边界定位，兼容负坐标副屏。
- **F-27 定时回调清理（`wecom_bulk/app.py`, `wecom_bulk/project_ui.py`, `wecom_bulk/account_ui.py`）**：为主窗口、结果保存框、账号选择框统一保存 `after_id`，并在 `close()` 与 `<Destroy>` 时执行 `after_cancel`。
- **F-28 状态目录保守清理与日志轮转（`wecom_bulk/service.py`, `wecom_bulk/app.py`）**：`operation.log` 超过 2MB 自动轮转为 `operation.log.1`；启动后台调用 `Service.prune_state()`，严格保留活跃 `last-job`、最近 30 个任务及被引用原图，不触碰项目回执与通知目录。
- **F-29 `.part` 临时文件唯一命名（`wecom_bulk/export.py`, `wecom_bulk/service.py`, `wecom_bulk/package.py`）**：改为随机后缀 `.part`，避免异常中断残留阻断首次重试。
- **F-30 `explorer.exe /select,` 参数合并（`wecom_bulk/package.py`）**：改为单参数 `f"/select,{path}"`，修复含逗号路径定位问题。
- **F-31 启动脚本与安装包配置（`启动开发版.cmd`, `packaging/WeComDesk.iss`）**：`启动开发版.cmd` 补全 `%*` 参数透传；移除 `WeComDesk.iss` 重复匹配 `WeComDesk.exe` 的条目。

## 阶段 2 验收证据

- 全量测试日志：`test_logs/stage2_tests.log`（99 项全部通过，`invalid command name` 泄漏计数 = 0）。
- 说明：真实物理双屏硬件定位需在多屏物理机上人工复核，代码路径已通过副屏负坐标单测验证。
