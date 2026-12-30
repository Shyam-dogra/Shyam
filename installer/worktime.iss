; WorkTime Windows installer v1.0 (Inno Setup 6)
; Build: run agent/build_agent.py first, then:  ISCC.exe installer\worktime.iss
; Output: agent\dist\WorkTimeSetup.exe
; Silent install for many PCs:  WorkTimeSetup.exe /VERYSILENT /SUPPRESSMSGBOXES

#define AppName "WorkTime"
#ifndef AppVersion
  #define AppVersion "1.0"
#endif

[Setup]
; AppId must never change, or upgrades install side by side
AppId={{AF4F6946-7A70-42AE-9B54-E20D72C20658}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=WorkTime
; Per-user install: no admin rights / UAC prompt needed
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\WorkTime
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
InfoBeforeFile=notice.txt
OutputDir=..\agent\dist
OutputBaseFilename=WorkTimeSetup
SetupIconFile=..\agent\build\worktime.ico
UninstallDisplayIcon={app}\WorkTime.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Files]
Source: "..\agent\dist\WorkTime.exe"; DestDir: "{app}"; Flags: ignoreversion

[Registry]
; Start automatically when the user signs in to Windows
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "WorkTime"; ValueData: """{app}\WorkTime.exe"""; Flags: uninsdeletevalue

[Run]
; Start right after install (also in silent mode)
Filename: "{app}\WorkTime.exe"; Description: "Start WorkTime now"; Flags: nowait postinstall

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im WorkTime.exe"; Flags: runhidden; RunOnceId: "StopWorkTime"
