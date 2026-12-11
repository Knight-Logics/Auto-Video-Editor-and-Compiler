$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$SpecFile = Join-Path $ProjectDir "BMagic_AutoVidCompiler_PERFECT.spec"
$OutputExe = Join-Path $ProjectDir "dist\Auto_Video_Compiler.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Virtual environment Python not found at $VenvPython. Create .venv and install requirements.txt first."
}

Push-Location $ProjectDir
try {
    Write-Host "[BUILD] Running PyInstaller for Auto_Video_Compiler.exe..."
    & $VenvPython -m PyInstaller --noconfirm --clean $SpecFile
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }

    if (-not (Test-Path -LiteralPath $OutputExe)) {
        throw "Expected executable not found at $OutputExe"
    }

    $Info = Get-Item -LiteralPath $OutputExe
    if ($Info.Length -le 0) {
        throw "Built executable is empty: $OutputExe"
    }

    Write-Host ("[OK] Built {0} ({1:N0} bytes / {2:N2} MB)" -f $Info.FullName, $Info.Length, ($Info.Length / 1MB))
}
finally {
    Pop-Location
}
