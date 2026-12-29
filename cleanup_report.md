# 阶段 3 代码减法与结构治理报告

## 清理与收敛汇总

在阶段 1 与阶段 2 全部 99 项测试通过后，对核查报告中列出的全部冗余/死代码项执行了全仓引用搜索（涵盖 `.py`、`.spec`、`.iss`、`.ps1`、`.cmd`、`.md`），仅删除零引用且无研究/兼容价值的代码，保留有测试、诊断或旧版入口价值的模块。

### 1. 已删除的文件与代码

| 目标 | 类型 | 核实依据 | 处理结果 |
|---|---|---|---|
| `wecom_bulk/order_ui.py` | 整个文件（75 行） | 全仓 0 引用，已被 `wecom_bulk/project_ui.py` 完全取代，且自身存在未修缺陷 | 已删除 |
| `wecom_bulk/acquire.py:bubble_box`, `recognize_card` | 废弃函数（~55 行） | 全仓 0 引用（`MERGED_CARD_FIX.md` 记录因误拒合法卡片废弃），并清理未使用的 `Counter`/`hashlib`/`Image`/`ImageChops`/`ImageDraw` | 已删除 |
| `wecom_bulk/service.py:scan_ordinary_accounts` | 未使用方法 | 全仓 0 引用，连带移除未使用的 `scan_accounts`/`ScanReport` 导入 | 已删除 |
| `wecom_bulk/accounts.py:verified_accounts`, `needs_confirm_accounts` | 未使用属性 | 全仓 0 引用 | 已删除 |
| `wecom_bulk/paths.py:resource_root` | 未使用函数 | 全仓 0 引用（全部调用方使用 `resource_path()`）；同时为 `debug_dir()` 补全 `OSError` 回退 | 已删除 |
| `wecom_bulk/ui.py`（未用 `Path`、`root.button_images`） | 死代码 | 全仓 0 引用 | 已删除 |
| `wecom_bulk/project_ui.py:export_package` | 未使用方法 | 全仓 0 引用 | 已删除 |
| `wecom_bulk/ordinary.py`（未用 `Path`） | 未使用导入 | 全仓 0 引用 | 已删除 |

### 2. 已收敛的重复实现

- **按键松开等待**：在 `wecom_bulk/acquire.py` 抽取 `wait_modifiers_released()`，`ordinary.py:released()` 直接复用。
- **账号别名写入**：在 `wecom_bulk/service.py` 抽取 `_set_alias_locked()`，`set_account_alias()` 与 `bind_ordinary_account()` 复用。
- **DPI 缩放计算**：在 `wecom_bulk/ui.py` 抽取 `ui_scale()`，`account_ui.py` 与 `project_ui.py` 复用。
- **右键菜单坐标 DPI 换算**：`acquire.py:_menu_click_point()` 由 `acquire.py` 与 `ordinary.py` 共同复用。
- **资料包名称校验**：`package.py:_validate_package_name()` 由 `build_package()` 与 `build_standard_zip()` 共用。

### 3. 核实后明确保留的模块（不盲删）

- `wecom_bulk/orders.py` 中的 `Orders` 类：被现有 `tests/test_orders.py` 5 项安全护栏测试直接覆盖，保留以维持测试与历史数据兼容。
- `wecom_bulk/capture.py`、`wecom_bulk/verify.py`、`wecom_bulk/probe.py`：在 `docs/BULK_ROUTE_LOCAL_VALIDATION.md` 中作为独立 CLI 校验/抓包工具文档化，保留。
- `wecom_export/` 其余模块：由 `启动旧版MVP.cmd`、`诊断窗口.cmd` 与 `tests/test_safety.py` 引用，保留。
- 8 个本地 `tools/*.py` 验收脚本：已在 `.gitignore` 中明确归类为本地内部验收脚本，不进入 Git 仓库，按规则保留本地文件不擅删。

## 阶段 3 验收

全量测试日志：`test_logs/stage3_tests.log`（99 项测试全部通过，无退化）。
