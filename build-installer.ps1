param(
    [switch]$SkipDependencyInstall,
    [switch]$WithoutTemplate
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$requirements = Join-Path $root "requirements.txt"
$buildRequirements = Join-Path $root "requirements-build.txt"
$versionFile = Join-Path $root "app_version.txt"
$venvDirectory = Join-Path $root ".venv-packaging"
$appVersion = (Get-Content $versionFile -Raw).Trim()
if ($appVersion -notmatch '^\d+\.\d+\.\d+$') {
    throw "app_version.txt must contain a stable version such as 1.0.1."
}
$pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $pythonCommand) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
}
if (-not $pythonCommand) {
    throw "Python 3 is required on the build computer to create the installer."
}

if (-not (Test-Path (Join-Path $venvDirectory "Scripts\python.exe"))) {
    & $pythonCommand.Source -m venv $venvDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the packaging virtual environment."
    }
}

$buildPython = Join-Path $venvDirectory "Scripts\python.exe"
if (-not $SkipDependencyInstall) {
    & $buildPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "Could not upgrade pip in the packaging environment."
    }
    & $buildPython -m pip install -r $requirements -r $buildRequirements
    if ($LASTEXITCODE -ne 0) {
        throw "Could not install application and packaging dependencies."
    }
}

$innoCompilerCommand = Get-Command ISCC.exe -ErrorAction SilentlyContinue
$innoCompilerPath = if ($innoCompilerCommand) {
    $innoCompilerCommand.Source
} else {
    $compilerCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ([Environment]::GetFolderPath("ProgramFilesX86")) "Inno Setup 6\ISCC.exe")
    )
    $compilerCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $innoCompilerPath) {
    throw "Inno Setup 6 is required to create the Windows installer. Install it, then rerun this script."
}

$distributionName = if ($WithoutTemplate) { "dist-no-template" } else { "dist" }
$workDirectoryName = if ($WithoutTemplate) {
    "build\pyinstaller-no-template"
} else {
    "build\pyinstaller"
}

if (-not $WithoutTemplate) {
    $blenderCommand = Get-Command blender.exe -ErrorAction SilentlyContinue
    $blenderPath = if ($blenderCommand) { $blenderCommand.Source } else { $null }
    if (-not $blenderCommand) {
        $blenderCandidates = @(
            Get-ChildItem "${env:ProgramFiles}\Blender Foundation" -Filter blender.exe -File -Recurse -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending
        )
        if ($blenderCandidates.Count -gt 0) {
            $blenderPath = $blenderCandidates[0].FullName
        }
    }
    if (-not $blenderPath) {
        throw "Blender is required on the build computer to pack template.blend, but Blender is not included in the installer."
    }

    $sourceTemplate = Join-Path $root "template.blend"
    if (-not (Test-Path $sourceTemplate)) {
        throw "The source Blender template is missing: $sourceTemplate"
    }

    $installerBuildDirectory = Join-Path $root "installer_build"
    New-Item -ItemType Directory -Path $installerBuildDirectory -Force | Out-Null
    $packedTemplate = Join-Path $installerBuildDirectory "template.blend"
    $escapedPackedTemplate = $packedTemplate.Replace("\", "\\").Replace("'", "\'")
    $packExpression = "import bpy; bpy.ops.file.pack_all(); missing=[image.name for image in bpy.data.images if image.filepath and not image.packed_file]; assert not missing, 'Unpacked image assets: ' + ', '.join(missing); bpy.ops.wm.save_as_mainfile(filepath=r'$escapedPackedTemplate')"
    & $blenderPath --background $sourceTemplate --python-expr $packExpression
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $packedTemplate)) {
        throw "Blender failed to create the self-contained installer template."
    }
}

$specFile = Join-Path $root "ExerciseAnimator.spec"
if ($WithoutTemplate) {
    $env:EXERCISE_ANIMATOR_NO_TEMPLATE = "1"
} else {
    Remove-Item Env:EXERCISE_ANIMATOR_NO_TEMPLATE -ErrorAction SilentlyContinue
}
try {
    & $buildPython -m PyInstaller --noconfirm --clean --workpath (Join-Path $root $workDirectoryName) --distpath (Join-Path $root $distributionName) $specFile
    $pyInstallerExitCode = $LASTEXITCODE
} finally {
    Remove-Item Env:EXERCISE_ANIMATOR_NO_TEMPLATE -ErrorAction SilentlyContinue
}
if ($pyInstallerExitCode -ne 0) {
    throw "PyInstaller failed to build the application."
}

$applicationDirectory = Join-Path (Join-Path $root $distributionName) "ExerciseAnimator"
$sensitiveFiles = Get-ChildItem $applicationDirectory -File -Recurse |
    Where-Object {
        @(
            ".env",
            "coacharn-5d339-firebase-adminsdk-vlui8-5534a3df2c.json",
            "blender.exe"
        ) -contains $_.Name
    }
if ($sensitiveFiles) {
    throw "A secret or excluded media/runtime file was unexpectedly included in the application bundle."
}
if ($WithoutTemplate -and (Test-Path (Join-Path $applicationDirectory "template.blend"))) {
    throw "The no-template build unexpectedly contains template.blend."
}

$installerScript = Join-Path $root "installer.iss"
$innoArguments = @(
    "/DAppVersion=$appVersion",
    "/DAppDistDirectory=$distributionName"
)
if ($WithoutTemplate) {
    $innoArguments += "/DAppBuildVariant=-NoTemplate"
}
Push-Location $root
try {
    & $innoCompilerPath @innoArguments $installerScript
    $innoExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
if ($innoExitCode -ne 0) {
    throw "Inno Setup failed to create the installer."
}

Write-Host "Installer created in $(Join-Path $root 'installer_output')."
