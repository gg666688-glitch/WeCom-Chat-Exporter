; Inno Setup 6 script for WeCom Desk v1.0.0 (Windows x64, per-user non-admin installer)
; Hard data-protection guarantees:
;   1. Program files install to {localappdata}\Programs\WeCom Desk (customizable).
;   2. User data is NEVER stored inside {app} and NEVER deleted during upgrade or uninstall.
;   3. Existing D:\WeComExporterData or %LOCALAPPDATA%\WeComChatExporter data is preserved untouched.

#define MyAppName "WeCom Desk"
#define MyAppSubtitle "WeCom Chat Data Workspace"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "WeCom Desk"
#define MyAppExeName "WeComDesk.exe"
#define MyAppMutex "Local\WeComDeskRunning,Local\WeComBulkExporter"

#ifndef DistDir
  #define DistDir "..\dist\WeComDesk"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist\release"
#endif

[Setup]
AppId={{6D7C3B14-9F52-4A9E-8C21-3E7A1D92B40F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments={#MyAppSubtitle}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableDirPage=no
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=WeComDesk-Setup-{#MyAppVersion}
SetupIconFile=..\tool-icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
AppMutex={#MyAppMutex}
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=即将安装 [name/ver]（WeCom Chat Data Workspace）。%n%n本软件为独立本地工具（非腾讯/企业微信官方软件），无需单独安装 Python。%n%n数据安全提示：聊天导出记录、配置与项目索引保存在独立的用户数据目录，安装、升级或卸载均不会覆盖或删除您的历史数据。
FinishedLabel=已完成 [name] 安装。%n%n您可以通过桌面或开始菜单启动 WeCom Desk。用户数据默认保留在独立数据目录（兼容已有 D:\WeComExporterData，新用户使用 %LOCALAPPDATA%\WeComChatExporter）。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 (&D)"; GroupDescription: "附加任务："

[Files]
; Only bundle verified PyInstaller onedir program files. Never package user data.
Source: "{#DistDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "{#MyAppSubtitle}"; AppUserModelID: "WeComDesk.App.1.0"
Name: "{autoprograms}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "{#MyAppSubtitle}"; Tasks: desktopicon; AppUserModelID: "WeComDesk.App.1.0"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

; NOTE: No [UninstallDelete] rules targeting user data directories.
; Uninstall strictly removes only files installed by [Files] and shortcuts created by [Icons].
