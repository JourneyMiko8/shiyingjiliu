; 拾影·集流 v4.0.9 安装版（Inno Setup 6）
; 编译: node_modules\innosetup\bin\ISCC.exe .build\installer\shiying_setup.iss

#define MyAppName "拾影·集流"
#define MyAppVersion "4.0.9"
#define MyAppExeName "拾影集流.exe"
#define Src "D:\WorkBuddy\视频下载\2026-12-24_W52_拾影集流"

[Setup]
AppId={{7A3F2C91-8D64-4E52-B1A9-2C5E8F01A707}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion} (安装版)
AppPublisher=Journey
DefaultDirName={autopf}\ShiyingJiliu
DefaultGroupName={#MyAppName}
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile={#Src}\public\icons\shiying.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
OutputDir=D:\WorkBuddy\视频下载
OutputBaseFilename=拾影集流_v4.0.9_安装版_2027-01-01_W53
; 卸载时若用户数据( downloads / 文案 / 记录 )存在，保留不删

[Messages]
SelectDirDesc=Where should {#MyAppName} be installed?
SelectDirLabel3=Setup will install {#MyAppName} into the following folder. 中文路径可用，但建议避免空格过多的目录。
FinishedLabelNoIcons=安装完成！{#MyAppName} v{#MyAppVersion} 已安装到 [name]。
FinishedLabel=安装完成！{#MyAppName} v{#MyAppVersion} 已安装到 [name]。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 (Create &desktop shortcut)"; GroupDescription: "Additional icons:"

[Files]
; 主程序与启动文件
Source: "{#Src}\拾影集流.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\server.cjs"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\bench_node.cjs"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\launch.cjs"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\components.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\README.md"; DestDir: "{app}"; Flags: ignoreversion
; 目录（排除开发产物：build / .build / data / node_modules / .git / .workbuddy / docs 大目录 / backend 死模块）
Source: "{#Src}\dist\*"; DestDir: "{app}\dist"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Src}\public\*"; DestDir: "{app}\public"; Excludes: "favicons.db"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Src}\backend\*"; DestDir: "{app}\backend"; Excludes: "proxy.py,watermark_add.py,__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Src}\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Src}\engine\*"; DestDir: "{app}\engine"; Excludes: "downloads,logs,page_snapshots,test,records.db,records.db-shm,records.db-wal,.wx_channel_mcp_token,hardware_fingerprint.json,config.yaml"; Flags: ignoreversion recursesubdirs createallsubdirs
; 引擎 MITM 根证书（downloads 运行时目录整体排除后单独补录）
Source: "{#Src}\engine\wx_channel\downloads\SunnyRoot.cer"; DestDir: "{app}\engine\wx_channel\downloads"; Flags: ignoreversion
; 干净引擎默认配置（不含本机 machine_id，排除原 config.yaml 后单独补录）
Source: "{#Src}\.build\installer\config_clean.yaml"; DestDir: "{app}\engine\wx_channel"; DestName: "config.yaml"; Flags: ignoreversion
Source: "{#Src}\components\*"; DestDir: "{app}\components"; Flags: ignoreversion recursesubdirs createallsubdirs
; Scripts 为 pip 生成的一次性启动器，硬编码本机路径，应用不调用，整目录排除
Source: "{#Src}\runtime\*"; DestDir: "{app}\runtime"; Excludes: "Scripts,__pycache__,*.pyc,*.pyo"; Flags: ignoreversion recursesubdirs createallsubdirs
; docs 仅两份干净用户文档（其余开发方案含本机路径/示例短链，一律不进包）
Source: "{#Src}\docs\使用手册.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "{#Src}\docs\架构说明.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Dirs]
Name: "{app}\data"; Permissions: users-modify

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName} (Launch application)"; Flags: nowait postinstall skipifsilent
