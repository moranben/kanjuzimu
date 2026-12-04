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
#define MyAppVersion "1.5.0"
#define MyAppExeName "KanJuZimu.exe"
; 注意末尾的双花括号：{{ 是 Inno 的转义（表示字面量 {），但 }} 不会被转义，
; 所以实际 AppId 是 {GUID}} 这样带两个右括号的形式。已发布版本都用这个名字，
; 改成单括号会让安装程序认不出旧版本、装成第二份，切勿修改。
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
; 目录页保留在向导里，但由 [Code] 的 ShouldSkipPage 决定是否真的显示：
; 选了「沿用原有安装路径」就跳过，选了「自定义」才进入标准目录页。
; 不能留给默认的 auto——那会在检测到已安装时直接隐藏整页，用户想改路径都没入口。
DisableDirPage=no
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
  LocPage: TWizardPage;     { 「沿用原路径 / 自定义」选择页，无旧安装时不创建 }
  UseOldDir: Boolean;       { 当前选择：True 表示沿用原有目录 }

procedure OnUseOldClick(Sender: TObject);
begin
  UseOldDir := True;
end;

procedure OnUseNewClick(Sender: TObject);
begin
  UseOldDir := False;
end;

{ 有旧安装时才建这个页：让用户在「沿用原目录」和「自己选一个」之间明确二选一，
  而不是像以前那样目录页被 Inno 的 auto 规则悄悄跳过、连去哪装的都看不到。 }
procedure CreateLocationPage();
var
  Page: TWizardPage;
  RadioOld, RadioNew: TNewRadioButton;
  Tip: TNewStaticText;
begin
  Page := CreateCustomPage(wpWelcome, '选择安装位置',
    '检测到已安装的旧版本。可以沿用原来的文件夹，也可以安装到别的地方。');
  LocPage := Page;

  RadioOld := TNewRadioButton.Create(Page);
  RadioOld.Parent := Page.Surface;
  RadioOld.Left := 0;
  RadioOld.Top := 0;
  RadioOld.Width := Page.SurfaceWidth;
  RadioOld.Caption := '沿用原有安装路径：' + ExistingDir;
  RadioOld.Checked := True;
  RadioOld.OnClick := @OnUseOldClick;

  RadioNew := TNewRadioButton.Create(Page);
  RadioNew.Parent := Page.Surface;
  RadioNew.Left := 0;
  RadioNew.Top := RadioOld.Top + ScaleY(32);
  RadioNew.Width := Page.SurfaceWidth;
  RadioNew.Caption := '自定义安装路径';
  RadioNew.OnClick := @OnUseNewClick;

  Tip := TNewStaticText.Create(Page);
  Tip.Parent := Page.Surface;
  Tip.Left := ScaleX(18);
  Tip.Top := RadioNew.Top + ScaleY(26);
  Tip.Width := Page.SurfaceWidth;
  Tip.Caption := '选「自定义」后，下一步会打开文件夹选择界面。';
end;

function HasProgram(Dir: String): Boolean;
var
  D: String;
begin
  { 注册表里的 InstallLocation 常带尾部反斜杠，先去掉避免拼出双斜杠 }
  D := RemoveBackslashUnlessRoot(Dir);
  { 认 KanJuZimu.exe 或卸载器任一存在，避免半删状态被漏判 }
  Result := (D <> '') and
            (FileExists(AddBackslash(D) + 'KanJuZimu.exe') or
             FileExists(AddBackslash(D) + 'unins000.exe'));
end;

function FromRegistry(): String;
var
  S: String;
begin
  Result := '';
  { InstallLocation 与 Inno Setup: App Path 都试，含全机与当前用户两种安装 }
  if RegQueryStringValue(HKCU,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}}_is1',
       'InstallLocation', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKLM,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}}_is1',
       'InstallLocation', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKCU,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}}_is1',
       'Inno Setup: App Path', S) and HasProgram(S) then
    Result := S
  else if RegQueryStringValue(HKLM,
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C4E2F1-9B3D-45A6-8E17-2C5F0B4D7A93}}_is1',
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
  ExistingDir := RemoveBackslashUnlessRoot(ScanForInstall());
  UseOldDir := ExistingDir <> '';
  if ExistingDir <> '' then
  begin
    { 先写进目录页的输入框：该页被跳过时，安装目录就取这个值 }
    WizardForm.DirEdit.Text := ExistingDir;
    CreateLocationPage();
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if ExistingDir = '' then
  begin
    { 没装过旧版本，这页只剩一个「自定义」选项，没必要看 }
    if (LocPage <> nil) and (PageID = LocPage.ID) then
      Result := True;
    Exit;
  end;
  { 选了沿用原路径，标准目录页直接跳过 }
  if (PageID = wpSelectDir) and UseOldDir then
    Result := True;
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

  { 离开位置选择页：沿用原路径时要落盘到 DirEdit（目录页随后被跳过），
    同时在这里就做空间检查——跳过目录页时那边的检查不会执行 }
  if (LocPage <> nil) and (CurPageID = LocPage.ID) then
  begin
    if UseOldDir then
    begin
      if not HasEnoughSpace(ExistingDir) then
      begin
        MsgBox('原有安装目录所在磁盘剩余空间不足 8 GB。' + #13#10#13#10 +
               '可以选「自定义安装路径」换到空间充足的磁盘。', mbError, MB_OK);
        Result := False;
        Exit;
      end;
      WizardForm.DirEdit.Text := ExistingDir;
    end;
  end;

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
