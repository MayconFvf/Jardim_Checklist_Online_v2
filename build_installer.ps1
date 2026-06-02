param(
    [string]$PythonExe = ".\venv\Scripts\python.exe",
    [string]$InnoSetupCompiler = "$env:ProgramFiles(x86)\Inno Setup 6\ISCC.exe"
)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-Not (Test-Path $PythonExe)) {
    Write-Error "Python não encontrado em $PythonExe. Ative o venv ou ajuste o caminho."
    exit 1
}

Write-Host "Instalando dependências..."
& $PythonExe -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "Gerando EXE com PyInstaller..."
& $PythonExe -m PyInstaller --noconfirm --clean Checklist_Jardinagem.spec
if ($LASTEXITCODE -ne 0) { exit 1 }

if (-Not (Test-Path $InnoSetupCompiler)) {
    Write-Error "Compilador Inno Setup não encontrado em $InnoSetupCompiler. Instale o Inno Setup ou ajuste o caminho."
    exit 1
}

Write-Host "Compilando instalador Inno Setup..."
& $InnoSetupCompiler ".\Instalador_Checklist\instalador_checklist.iss"
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "Build concluído."
Write-Host "- EXE gerado em: .\dist"
Write-Host "- Instalador gerado em: .\Instalador_Checklist\build"
