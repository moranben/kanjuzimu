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
#define MyAppVersion "1.4.0"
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
; 程序启动时创建同名互斥量（见 single_instance.py），安装程序据此识别旧版本是否
; 还在运行。悬浮窗是无边框置顶窗口，单靠 Restart Manager 发 WM_CLOSE 不一定关得掉，
; 所以下面 [Code] 里另有强制结束的兜底。
AppMutex=KanJuZimu_SingleInstance_Mutex
CloseApplications=yes
; 装完由 [Run] 里的选项决定要不要启动，不在这里自动重启
RestartApplications=no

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
{ 安装位置的确定顺序：
  1. 注册表里 Inno 记录的 AppId 键（正常情况）
  2. 扫各固定磁盘根目录下的「看剧字幕」文件夹（应对卸载记录被清理工具删掉、
     导致安装程序"失忆"、把新版本装到另一个盘的情况）
  3. 都没有则用 DefaultDirName }

var
  ExistingDir: String;      { 探测到的旧安装目录，空表示没装过 }
  DirTipShown: Boolean;     { 目录页提示只弹一次 }

function HasProgram(Dir: String): Boolean;
begin
  { 认 KanJuZimu.exe 或卸载器任一存在，避免半删状态被漏判 }
  Result := (Dir <> '') and
            (FileExists(AddBackslash(Dir) + 'KanJuZimu.exe') or
             FileExists(AddBackslash(Dir) + 'unins000.exe'));
end;

function FromRegistry(): String;
var
  S: String;
begin
  Result := '';
  { InstallLocation 与 Inno Setup: App Path 都试，含全机与当前用户两种安装 }
  if RegQueryStringValue(HKCU,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}_is1',
       'InstallLocation', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKLM,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}_is1',
       'InstallLocation', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKCU,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}_is1',
       'Inno Setup: App Path', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKLM,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}_is1',
       'Inno Setup: App Path', S) and HasProgram(S) then
    Result := S;
end;

function ScanForInstall(): String;
var
  I: Integer;
  Dir: String;
begin
  Result := FromRegistry();
  if Result <> '' then
    Exit;

  { 先看默认位置 }
  Dir := ExpandConstant('{autopf}\看剧字幕');
  if HasProgram(Dir) then
  begin
    Result := Dir;
    Exit;
  end;

  { 再扫各磁盘根目录（FileExists 对不存在的盘直接返回 False，不必枚举盘符类型） }
  for I := Ord('C') to Ord('Z') do
  begin
    Dir := Chr(I) + ':\看剧字幕';
    if HasProgram(Dir) then
    begin
      Result := Dir;
      Exit;
    end;
  end;
end;

{ 旧版本还在运行时先强杀，再开始复制文件。

  悬浮窗是无边框置顶窗口，卡在弹窗上时 Restart Manager 发 WM_CLOSE 也关不掉，
  安装程序只能报「无法关闭」却指不出具体原因。这里直接结束进程，最可靠。
  主程序退出时其拉起的 ollama serve 由作业对象连带终止，不会留下后台残留。 }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  if not CheckForMutexes('KanJuZimu_SingleInstance_Mutex') then
    Exit;

  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#MyAppExeName}', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1500);

  { 仍能查到互斥量，说明进程没被结束（例如它以管理员权限运行、当前安装不是） }
  if CheckForMutexes('KanJuZimu_SingleInstance_Mutex') then
    Result := '看剧字幕 正在运行，且无法自动关闭。' + #13#10#13#10 +
              '请手动关闭它的窗口，或在任务管理器里结束 KanJuZimu.exe 后点「重试」。';
end;

procedure InitializeWizard();
begin
  ExistingDir := ScanForInstall();
  if ExistingDir <> '' then
    WizardForm.DirEdit.Text := ExistingDir;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpSelectDir) and (ExistingDir <> '') and (not DirTipShown) then
  begin
    DirTipShown := True;
    MsgBox('检测到已安装的旧版本：' + #13#10 + ExistingDir + #13#10#13#10 +
           '安装目录已自动指向该处，继续安装会覆盖旧版程序。' + #13#10 +
           '已下载的翻译模型（ollama-models 目录）不在安装清单里，不会被删除。',
           mbInformation, MB_OK);
  end;
end;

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
