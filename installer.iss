#define AppName "Exercise Animator"
#ifndef AppVersion
#define AppVersion "0.0.0"
#endif
#ifndef AppDistDirectory
#define AppDistDirectory "dist"
#endif
#ifndef AppBuildVariant
#define AppBuildVariant ""
#endif
#define AppPublisher "Exercise Animator"
#define AppExeName "ExerciseAnimator.exe"

[Setup]
AppId={{04FE5943-1964-4B58-9610-004255872F83}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\ExerciseAnimator
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
OutputDir=installer_output
OutputBaseFilename=ExerciseAnimator-Setup-{#AppVersion}{#AppBuildVariant}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#AppDistDirectory}\ExerciseAnimator\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
Filename: "https://ollama.com/download"; Description: "Open Ollama download page (required for AI features)"; Flags: postinstall shellexec skipifsilent
