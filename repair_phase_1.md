# 阶段 1 修复与验收报告（P0 / P1）

## 阶段结论

阶段 1（A 基础架构与线程安全、B 核心采集与导出、C 资料包/归档/协作发送/UI 交互）全部 24 项 P0/P1 缺陷（`F-01` ~ `F-24`）已完成代码修复，并通过全量 93 项单元测试（原有 78 项 + 阶段 1 新增 15 项回归测试）。

## 修复清单与关键改动

### A. 基础架构与线程安全（F-01 ~ F-07）
- `wecom_bulk/accounts.py`：`account_key()` 统一先做 `Path.resolve(strict=False)`；`_inspect_cache_mapping()` 改为 `db_path.resolve().as_uri()` 并捕获 `ValueError`；`resolve_account()` 复用本次扫描已通过验证的账号条目，消除重复 SQLite 校验。
- `wecom_bulk/cache_probe.py`：SQLite 只读 URI 改为 `.resolve().as_uri()`；遍历 `clipboard_messages()` 全部根消息并安全防御非字节字段与缺失字段 8。
- `wecom_bulk/service.py`：新增 `get_setting()` / `update_settings()` 持锁读写接口；`resolve_ordinary_account()` 自动绑定时直接复用已校验条目；`Service.__init__` 与 `last_job()` 对损坏 JSON 备份/降级恢复；`default_cache_root()` 增加回退路径；`make_working_copy()` 允许自定义 `settings["output"]` 导出目录。
- `wecom_bulk/account_ui.py`：`AccountPickerDialog._rescan()` 改为 `queue.Queue` + 主线程定时轮询（销毁时 `after_cancel`），消除后台线程直接调用 Tk widget；重命名子窗口关闭后恢复父窗口 `grab_set()`。
- `wecom_bulk/app.py`：`Ctrl+Alt+F8`（`range_begin`）账号解析移至后台线程并通过 `range_begin_ready` 事件回传主线程；`set_cache`/`set_output`/`open_result` 增加异常防护与持锁设置更新；`Application` 保存 `_poll_after_id` 并跟踪活跃 `ResultDialog`，防止关闭主窗口时强杀正在归档/发送的保存框。
- `packaging/build_release.ps1`：`$Version` 默认空值，自动从 `wecom_bulk/__init__.py` 提取 `APP_VERSION`。

### B. 核心采集与导出（F-08 ~ F-13）
- `wecom_bulk/export.py`：`candidates()` 为单个缓存文件增加 `OSError` / `DecompressionBombError` / `ValueError` 隔离与空值防护，改用读取字节累加替代二次 `stat()`；`parse()` 防御非字节线协议字段。
- `wecom_bulk/acquire.py` & `wecom_bulk/ordinary.py`：新增 `_menu_click_point()` 按窗口矩形与截图尺寸比例换算点击坐标并校验缩放一致性；`GetDpiForWindow` 返回 0 时兜底 `1.0`；`ordinary.selected_rows()` / `begin()` / `finish()` 按 DPI 缩放复选框阈值与布局边距；`EnumWindows` 回调与 `finally` 中的 `PostMessage`/`backup.restore()` 全面加异常保护。
- `wecom_bulk/wire.py`：`clipboard_messages()` 兼容多项 Boost 帧之间的可选空格分隔符。
- `wecom_export/ocr.py`：`LocalOCR.read()` 超时后立即终止子进程避免队列 1-off 错位，过滤空 `words`，临时文件清理移入 `finally`，`close()` 防护 `OSError`。

### C. 资料包、归档、协作发送与 UI 交互（F-14 ~ F-24）
- `wecom_bulk/package.py`：`material_files()` 跳过以 `>` 开头的聊天正文引用行，彻底解决正文含 Markdown 链接阻断打包的问题；统一 `_validate_package_name()` 拦截非法/保留文件名；staging 与 `.zip.part` 使用唯一随机名。
- `wecom_bulk/projects.py`：`inventory()` 改为先拦截符号链接/联接点再 `os.walk(followlinks=False)`；`Projects.locked()` 使用线程局部重入计数消除同线程死锁；`archive()` 失败时自动清理 `.pending-*` 目录；`send()` 将外部 Orca CLI 网络调用移出文件锁，并在 `.cmd`/`.bat` 包装器下提前落盘通知文件。
- `wecom_bulk/orders.py`：`Orca.call()` 增加 `errors="replace"` 并拦截 `.cmd`/`.bat` 换行与超长参数。
- `wecom_bulk/native_dialogs.py`：`ask_directory()` 改为 `daemon=True` 并在父窗口销毁时安全退出，避免 `IndexError`。
- `wecom_bulk/ui.py` & `wecom_bulk/project_ui.py`：`ScrollBody` 修复精准触控板小 `delta` 滚轮与 `<Destroy>` 解绑；`ResultDialog.changed()` 跳过 UNC 路径即时探测并捕获 `OSError`；全链路 `os.startfile` 与 `clipboard_clear` 补齐异常处理；`ResultDialog` 退出时取消 `after` 回调。

## 阶段 1 验收证据

- 全量测试日志：`test_logs/stage1_tests.log`（93 项测试全部通过，原有 78 项 + 新增 `tests/test_stage1_regressions.py` 15 项）。
- 原报告 3 个现场复现缺陷（`account_key` 规范化、相对路径 SQLite URI、聊天正文 Markdown 链接阻断打包）均已在 `tests/test_stage1_regressions.py` 中纳入自动化回归并验证通过。
