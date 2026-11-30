<#
  Compila Optimizador PC: icono -> versión -> ejecutable (PyInstaller) -> autoprueba -> instalador (Inno Setup).

  Uso (desde la carpeta del proyecto):
      powershell -ExecutionPolicy Bypass -File build\build.ps1

  La compilación se hace FUERA de OneDrive (en %USERPROFILE%\OptimizadorPC_build) para no sincronizar
  cientos de MB. El instalador final se copia a la carpeta "instalador" del proyecto.
#>
$ErrorActionPreference = "Stop"
$Root    = Split-Path -Parent $PSScriptRoot
$Py      = Join-Path $env:USERPROFILE ".venvs\optimizadorpc\Scripts\python.exe"
$Out     = Join-Path $env:USERPROFILE "OptimizadorPC_build"
$Dist    = Join-Path $Out "dist"
$Work    = Join-Path $Out "work"

if (-not (Test-Path $Py)) { throw "No existe el entorno virtual ($Py). Ejecuta antes ejecutar.bat." }

# Versión desde app/__init__.py
$Version = (Select-String -Path (Join-Path $Root "app\__init__.py") -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
$Parts   = ($Version.Split(".") + @("0", "0", "0"))[0..3] -join ", "
Write-Host "== Optimizador PC $Version"

# 1. Icono
& $Py (Join-Path $Root "build\make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Error generando el icono" }

# 2. Información de versión del .exe
$vi = Join-Path $Root "build\version_info.py"
$text = (Get-Content $vi -Raw -Encoding UTF8) `
    -replace 'filevers=\([^)]*\)', "filevers=($Parts)" `
    -replace 'prodvers=\([^)]*\)', "prodvers=($Parts)" `
    -replace '"FileVersion", "[^"]*"', "`"FileVersion`", `"$Version`"" `
    -replace '"ProductVersion", "[^"]*"', "`"ProductVersion`", `"$Version`""
# Sin BOM (Set-Content -Encoding UTF8 de PowerShell 5.1 lo añade y rompe la lectura)
[IO.File]::WriteAllText($vi, $text, (New-Object System.Text.UTF8Encoding($false)))

# 3. Ejecutable
& $Py -m PyInstaller (Join-Path $Root "build\OptimizadorPC.spec") --noconfirm --clean --distpath $Dist --workpath $Work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falló" }
$Exe = Join-Path $Dist "OptimizadorPC\OptimizadorPC.exe"

# 4. Autoprueba del ejecutable (recorre todas las páginas sin cambiar nada)
$Report = Join-Path $Out "selftest.json"
$p = Start-Process -FilePath $Exe -ArgumentList "--selftest `"$Report`"" -PassThru -Wait
$r = Get-Content $Report -Raw | ConvertFrom-Json
Write-Host ("Autoprueba: ok={0} paginas={1} muestras={2} presentmon={3}" -f $r.ok, ($r.pages.PSObject.Properties | Measure-Object).Count, $r.monitor_samples, [bool]$r.presentmon)
if ($p.ExitCode -ne 0 -or -not $r.ok) { throw "La autoprueba del ejecutable falló: revisa $Report" }

# 5. ZIP portable para compartir (programa + manual + LÉEME + licencias)
$Repo = if ($env:OPTPC_REPO) { $env:OPTPC_REPO } else { "(ver la página del proyecto)" }
$Stage = Join-Path $Out "portable\Optimizador PC"
if (Test-Path (Split-Path $Stage)) { Remove-Item (Split-Path $Stage) -Recurse -Force }
New-Item -ItemType Directory -Force $Stage | Out-Null
Copy-Item "$Dist\OptimizadorPC\*" $Stage -Recurse -Force
Copy-Item (Join-Path $Root "docs\MANUAL.md") (Join-Path $Stage "Manual de uso.md")
& $Py (Join-Path $Root "build\collect_licenses.py") $Stage
if ($LASTEXITCODE -ne 0) { throw "Error reuniendo las licencias" }
$ExeHash = (Get-FileHash (Join-Path $Stage "OptimizadorPC.exe") -Algorithm SHA256).Hash
$Leeme = [IO.File]::ReadAllText((Join-Path $Root "docs\LEEME_portable.txt"), [Text.Encoding]::UTF8)
$Leeme = $Leeme.Replace("{version}", $Version).Replace("{sha256}", $ExeHash).Replace("{repo}", $Repo)
[IO.File]::WriteAllText((Join-Path $Stage "LÉEME.txt"), $Leeme, (New-Object System.Text.UTF8Encoding($true)))
$Dest = Join-Path $Root "instalador"
New-Item -ItemType Directory -Force $Dest | Out-Null
$Zip = Join-Path $Dest "OptimizadorPC-$Version-portable.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path $Stage -DestinationPath $Zip -CompressionLevel Optimal
$ZipHash = (Get-FileHash $Zip -Algorithm SHA256).Hash
Set-Content -Path "$Zip.sha256.txt" -Value "$ZipHash  $(Split-Path $Zip -Leaf)" -Encoding ASCII
Write-Host ("ZIP portable: {0} ({1:N1} MB) SHA256 {2}" -f $Zip, ((Get-Item $Zip).Length / 1MB), $ZipHash)

# 6. Instalador (si Inno Setup está instalado)
$Candidates = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
                "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "$env:USERPROFILE\Inno Setup 6\ISCC.exe")
# También donde lo registró su instalador (instalación para todos o solo para el usuario)
foreach ($hive in "HKCU", "HKLM") {
    foreach ($view in "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall") {
        $k = "${hive}:\$view\Inno Setup 6_is1"
        if (Test-Path $k) { $Candidates += Join-Path (Get-ItemProperty $k).InstallLocation "ISCC.exe" }
    }
}
$Iscc = $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($Iscc) {
    & $Iscc "/DAppVersion=$Version" "/DSourceDir=$Dist\OptimizadorPC" "/DOutputDir=$Out\installer" (Join-Path $Root "build\installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup falló" }
    $Setup = Get-ChildItem "$Out\installer\*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $Dest = Join-Path $Root "instalador"
    New-Item -ItemType Directory -Force $Dest | Out-Null
    Copy-Item $Setup.FullName $Dest -Force
    Write-Host "Instalador: $(Join-Path $Dest $Setup.Name)"
} else {
    Write-Host "Inno Setup no está instalado: se omite el instalador. El programa está en $Dist\OptimizadorPC"
}
