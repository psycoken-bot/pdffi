; Inno Setup Script for PDF Editor
; See https://jrsoftware.org/ishelp/ for documentation

[Setup]
AppName=PDF Editor
AppVersion=0.1.0
AppPublisher=PDF Editor Team
DefaultDirName={autopf}\PDFEditor
DefaultGroupName=PDF Editor
OutputDir=Output
OutputBaseFilename=PDFEditor-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\PDFEditor.exe
SetupIconFile=assets\icon.ico
LicenseFile=
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "main.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PDF Editor"; Filename: "{app}\PDFEditor.exe"
Name: "{group}\Uninstall PDF Editor"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PDF Editor"; Filename: "{app}\PDFEditor.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "fileassoc"; Description: "Associate .pdf files with PDF Editor"; GroupDescription: "File associations:"

[Registry]
; File association (optional, user-prompted)
Root: HKCU; Subkey: "Software\Classes\.pdf"; ValueType: string; ValueName: ""; ValueData: "PDFEditor.Document"; Flags: uninsdeletevalue; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\PDFEditor.Document"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\PDFEditor.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\PDFEditor.exe,0"; Tasks: fileassoc
Root: HKCU; Subkey: "Software\Classes\PDFEditor.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PDFEditor.exe"" ""%1"""; Tasks: fileassoc

[Run]
Filename: "{app}\PDFEditor.exe"; Description: "Launch PDF Editor"; Flags: nowait postinstall skipifsilent
