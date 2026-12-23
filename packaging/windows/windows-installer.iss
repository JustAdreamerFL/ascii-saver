; Inno Setup script for the ASCII Saver Windows installer.
;
; The staging tree is produced by stage-runtime.sh: a self-contained MSYS2
; UCRT64 runtime (Python, GTK4, libadwaita) plus the application files.
; Compile through build-installer.ps1, which fills in the defines below.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef StagingDir
  #define StagingDir "..\..\dist\win-stage"
#endif
#ifndef InstallerOutputDir
  #define InstallerOutputDir "..\..\dist"
#endif
#ifndef IconFile
  #define IconFile "..\..\data\icons\com.github.justadreamerfl.asciisaver.ico"
#endif

[Setup]
AppId={{5D2A8C41-9E7B-4F3A-B6C8-2F1D0E9A7B34}
AppName=ASCII Saver
AppVersion={#MyAppVersion}
AppVerName=ASCII Saver {#MyAppVersion}
AppPublisher=ASCII Saver
AppPublisherURL=https://github.com/JustADreamerFL/ascii-saver
DefaultDirName={localappdata}\Programs\ASCII Saver
DefaultGroupName=ASCII Saver
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#InstallerOutputDir}
OutputBaseFilename=ASCII-Saver-{#MyAppVersion}-win64-x86_64-installable
Compression=lzma2
SolidCompression=yes
WizardStyle=modern dynamic
SetupLogging=yes
CloseApplications=yes
UninstallDisplayIcon={app}\app\icon.ico
SetupIconFile={#IconFile}
VersionInfoCompany=ASCII Saver
VersionInfoDescription=ASCII Saver installer
VersionInfoProductName=ASCII Saver
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "slovak"; MessagesFile: "compiler:Languages\Slovak.isl"

[Tasks]
Name: "autostart"; Description: "Start ASCII Saver with Windows"; GroupDescription: "Startup:"; Flags: checkedonce
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#StagingDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Seed the user configuration without touching an existing one.
Source: "..\..\config\config.json"; DestDir: "{%USERPROFILE}\.config\ascii-saver"; Flags: onlyifdoesntexist
Source: "..\..\config\logo.txt"; DestDir: "{%USERPROFILE}\.config\ascii-saver"; Flags: onlyifdoesntexist

[Icons]
Name: "{autoprograms}\ASCII Saver"; Filename: "{app}\bin\pythonw.exe"; Parameters: """{app}\app\settings.py"""; WorkingDir: "{app}"; IconFilename: "{app}\app\icon.ico"
Name: "{autoprograms}\ASCII Saver command line"; Filename: "{app}\bin\ascii-saver.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\app\icon.ico"
Name: "{autoprograms}\Uninstall ASCII Saver"; Filename: "{uninstallexe}"; IconFilename: "{app}\app\icon.ico"
Name: "{autodesktop}\ASCII Saver"; Filename: "{app}\bin\pythonw.exe"; Parameters: """{app}\app\settings.py"""; WorkingDir: "{app}"; IconFilename: "{app}\app\icon.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ASCII Saver Watcher"; ValueData: """{app}\bin\pythonw.exe"" ""{app}\app\watcher_windows.py"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\windows\postinstall.cmd"; Flags: runhidden waituntilterminated
Filename: "{app}\bin\pythonw.exe"; Parameters: """{app}\app\settings.py"""; Description: "{cm:LaunchProgram,ASCII Saver}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\windows\stop-app.cmd"; Flags: runhidden waituntilterminated; RunOnceId: "StopAsciiSaver"

[UninstallDelete]
; Runtime caches that Setup did not create.
Type: filesandordirs; Name: "{app}\app\__pycache__"
Type: filesandordirs; Name: "{app}\lib"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\share"
Type: filesandordirs; Name: "{app}\etc"
Type: filesandordirs; Name: "{app}\windows"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\cache"
Type: dirifempty; Name: "{app}"

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  { Stop the watcher and any running saver before replacing files. The helper
    only kills processes whose command line points into this install tree. }
  if FileExists(ExpandConstant('{app}\windows\stop-app.cmd')) then begin
    Exec(ExpandConstant('{app}\windows\stop-app.cmd'), '', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    Sleep(400);
  end;
end;
