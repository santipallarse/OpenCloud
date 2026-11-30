; Instalador de Optimizador PC (Inno Setup 6).
; Lo compila build\build.ps1 con:
;   ISCC.exe /DAppVersion=x.y.z /DSourceDir=<dist\OptimizadorPC> /DOutputDir=<salida> build\installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\OptimizadorPC"
#endif
#ifndef OutputDir
  #define OutputDir "..\instalador"
#endif

#define AppName "Optimizador PC"
#define AppExe "OptimizadorPC.exe"

[Setup]
AppId={{6F1C2B7E-9A4D-4E5B-8C3F-2D7A1B9E4C60}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Se instala sin pedir administrador (carpeta de programas del usuario); se puede elegir «para todos»
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=OptimizadorPC-{#AppVersion}-instalador
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\MANUAL.md"; DestDir: "{app}"; DestName: "Manual de uso.md"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autoprograms}\Manual de {#AppName}"; Filename: "{app}\Manual de uso.md"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Abrir {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  RemoveData: Boolean;

function InitializeUninstall(): Boolean;
begin
  // SuppressibleMsgBox: en desinstalación silenciosa se usa la respuesta por defecto
  // (continuar, pero NO borrar los datos del usuario).
  Result := SuppressibleMsgBox('Desinstalar Optimizador PC NO deshace los cambios que hayas aplicado con él.' + #13#10#13#10 +
    'Si quieres volver a dejar el equipo como estaba, cancela ahora, abre la aplicación y usa ' +
    'Historial › Restaurar todo. Después vuelve a desinstalar.' + #13#10#13#10 +
    '¿Continuar con la desinstalación?', mbConfirmation, MB_YESNO, IDYES) = IDYES;
  if Result then
    RemoveData := SuppressibleMsgBox('¿Borrar también tus datos (Historial de cambios, copias de seguridad, partidas ' +
      'grabadas y mediciones)?' + #13#10#13#10 + 'Si los borras, ya no podrás deshacer los cambios aplicados.',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and RemoveData then
    DelTree(ExpandConstant('{localappdata}\OptimizadorPC'), True, True, True);
end;
