; 看剧字幕 安装脚本（Inno Setup 6）
; 编译：ISCC.exe installer.iss
;
; 目录规划（全部自包含在安装目录，卸载可清理干净）：
;   {app}\KanJuZimu.exe      主程序
;   {app}\_internal\         Python 运行时与依赖
;   {app}\models\            语音识别模型（随包，离线可用）
;   {app}\runtime\           CUDA 运行库（N 卡识别加速，可选）
;
; 翻译引擎（Ollama）与翻译模型不随包分发：首次启动时程序自检，
; 缺引擎弹窗引导去官网装，缺模型自动下载。

#define MyAppName "看剧字幕"
#define MyAppVersion "1.0.0"
#define MyAppExeName "KanJuZimu.exe"
#define MyAppId "{{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppName}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\build\installer
OutputBaseFilename=KanJuZimu-Setup-{#MyAppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
InfoAfterFile=安装说明.txt
Compression=lzma2/max
SolidCompression=no
WizardStyle=modern
; 默认装到当前用户目录，普通用户无需管理员权限；高级用户可在向导里切到全机安装
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 程序 + 语音模型 + CUDA 库约 2 GB，留足余量避免装到一半失败
DiskSpanning=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："

[Files]
; 主程序与 Python 运行时
Source: "..\build\dist\KanJuZimu\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 语音识别模型，已是压缩过的权重，不再二次压缩以缩短安装时间
Source: "..\build\stage\models\*"; DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs createallsubdirs nocompression
; CUDA 运行库，供 N 卡机器识别加速（没有则跳过）
Source: "..\build\stage\runtime-dll\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
; 第三方组件许可说明
Source: "THIRD-PARTY-NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载{#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动{#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 翻译模型是程序运行时下载的，安装清单里没有登记，必须显式清理
Type: filesandordirs; Name: "{app}\ollama-models"
Type: dirifempty; Name: "{app}\models"
Type: dirifempty; Name: "{app}\runtime"

[Code]
{ 安装目录所在磁盘至少需要 8GB 可用空间（程序+模型+CUDA库约 3.8GB，另需解压余量） }
function HasEnoughSpace(Dir: String): Boolean;
var
  FreeBytes, TotalBytes: Int64;
begin
  Result := True;
  if GetSpaceOnDisk64(ExtractFileDrive(Dir), FreeBytes, TotalBytes) then
    Result := FreeBytes > Int64(8589934592);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    if not HasEnoughSpace(WizardDirValue) then
    begin
      MsgBox('所选磁盘剩余空间不足 8 GB。' + #13#10#13#10 +
             '本软件包含语音识别模型、CUDA 运行库与程序本体，安装后约占用 4 GB。' + #13#10 +
             '请换一个空间充足的磁盘，例如 D 盘。', mbError, MB_OK);
      Result := False;
    end;
  end;
end;
