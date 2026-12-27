; 逆水寒 · 领地战考勤助手 —— Inno Setup 6 安装脚本
; 编译： ISCC.exe work\installer.iss   （build_release_b.py 会自动调用）
; 设计：安装器本身不要管理员（PrivilegesRequired=lowest，装到用户目录、不弹 UAC），
;       程序启动时自己提权，这样安装过程对普通用户最省事，也不会污染 Program Files。

#define AppName "逆水寒·领地战考勤助手"
#define AppVer "1.0"
#define AppExe "领地战考勤.exe"
#define AppGroup "逆水寒领地战考勤"

[Setup]
AppId={{6F1C2A54-8E3B-4C77-9A21-5B3D7E0C9A11}
AppName={#AppName}
AppVersion={#AppVer}
AppVerName={#AppName} {#AppVer}
AppPublisher=俱乐部自用工具
DefaultDirName={localappdata}\Programs\领地战考勤
DefaultGroupName={#AppGroup}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
OutputBaseFilename=领地战考勤_v1.0_安装包
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AllowNoIcons=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "cn"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："

[Files]
Source: "..\release\_build\dist_b\领地战考勤\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
Name: "{app}\outputs"
Name: "{app}\logs"
Name: "{app}\work"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\使用说明"; Filename: "{app}\使用说明.html"
Name: "{group}\打开报表目录"; Filename: "{app}\outputs"
Name: "{group}\诊断（出问题时先跑这个）"; Filename: "{app}\诊断.bat"; WorkingDir: "{app}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\使用说明.html"; Description: "打开使用说明"; Flags: shellexec nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Description: "立即启动（会请求管理员权限）"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清缓存帧，报表和日志是用户的工作成果，卸载时保留。
Type: filesandordirs; Name: "{app}\work\scan_frames"
Type: filesandordirs; Name: "{app}\work\battle_frames"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Reports: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Reports := ExpandConstant('{app}\outputs');
    if DirExists(Reports) then
      MsgBox('已保留你的报表目录：' + #13#10 + Reports + #13#10#13#10 +
             '如果不再需要，可以手动删除。', mbInformation, MB_OK);
  end;
end;
