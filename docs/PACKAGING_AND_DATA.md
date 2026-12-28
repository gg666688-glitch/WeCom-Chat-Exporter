# WeCom Desk 打包与数据目录说明

本文档说明 **WeCom Desk**（WeCom Chat Data Workspace）Windows 安装版与便携版的构建方式、资源打包机制及数据保护规则。

> WeCom Desk 为独立本地桌面工具，非腾讯或企业微信官方软件；全程在本地运行，不上传聊天数据。

## 一、用户数据目录与数据保护策略

安装版与便携版均严格遵循**“程序文件与用户数据分离”**原则，默认使用同一套向后兼容的数据目录解析顺序（实现见 `wecom_bulk/paths.py:default_home()`）：

1. **显式环境变量 / 启动参数**：若设置了 `WECOM_EXPORTER_HOME`（或启动传入 `--home <目录>`），优先使用该目录。
2. **老用户向后兼容**：若本机已存在 `D:\WeComExporterData` 目录，自动继续使用，确保老用户历史配置、任务与导出记录无缝保留。
3. **新用户默认目录**：`%LOCALAPPDATA%\WeComChatExporter`（若环境变量不可用则回退 `%USERPROFILE%\WeComChatExporter`）。

### 为什么便携版默认不写入程序目录？

- 防止用户移动、替换或升级便携版文件夹时，误以为历史聊天记录或项目索引丢失，或在覆盖解压时意外清空数据。
- 若确实希望某份便携版使用完全独立的专用数据目录，可通过以下任一显式方式指定（不会影响默认数据）：
  - 命令行启动：`WeComDesk.exe --home "E:\MyWeComData"`
  - 环境变量启动：先设置 `WECOM_EXPORTER_HOME=E:\MyWeComData` 再运行 `WeComDesk.exe`

### 安装、升级与卸载的数据安全保证

- **安装**：默认安装到当前用户目录 `%LOCALAPPDATA%\Programs\WeCom Desk`（免管理员权限，支持自定义路径），绝不修改用户数据目录。
- **升级**：仅替换程序目录文件，保留全部历史聊天导出、设置（`settings.json`）、项目索引（`projects.json`）及任务缓存。
- **卸载**：仅删除安装程序写入的程序文件与快捷方式，**严禁删除任何用户数据目录**。

## 二、打包架构（阶段三构建说明）

- **构建工具链**：独立 Python 3.12 虚拟环境（通过 `uv` 创建在外部目录）+ PyInstaller 6 (`onedir`) + Inno Setup 6 (`ISCC.exe`)。
- **环境隔离**：`packaging/build_release.ps1` 默认在 `D:\WeComDesk-Build\`（无 D 盘时用 `%TEMP%\WeComDesk-Build`）中完成虚拟环境创建、PyInstaller 构建与输出，不触碰仓库内的 `.runtime/` 与 `.venv/`。
- **打包资产清单**：
  - `tool-icon.ico`（7 档完整尺寸图标）
  - `wecom_bulk/nap.png`（主界面插画）
  - `wecom_export/ocr.ps1`（Windows WinRT OCR 脚本）
  - `tzdata`（Windows 平台 `ZoneInfo` 运行必需的时区数据）
- **排除项**：`numpy`、`scipy`、`matplotlib`、`pandas`、`pytest`（主程序运行时不依赖），以及任何本地用户数据与日志。

## 三、复现构建命令（阶段三使用）

```powershell
powershell -ExecutionPolicy Bypass -File .\packaging\build_release.ps1 -Version 1.0.0
```

产出位于 `<BuildRoot>\release-1.0.0\`：
- `WeComDesk-Setup-1.0.0.exe`
- `WeComDesk-Portable-1.0.0.zip`
- `SHA256SUMS.txt`
