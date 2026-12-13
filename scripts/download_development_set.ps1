# Download only the privately selected cases, then prepare their blind copies.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$rootiqProject = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$rootiqPython = Join-Path $rootiqProject '.venv\Scripts\python.exe'
$env:TEMP = Join-Path $rootiqProject '.cache\temp'
$env:TMP = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = '1'

& $rootiqPython -B (Join-Path $PSScriptRoot 'prepare_development_set.py') --plan-only
if ($LASTEXITCODE -ne 0) { throw 'Development selection failed.' }
$rootiqPlan = Get-Content -LiteralPath (Join-Path $rootiqProject 'data\private\development_selection.json') -Raw | ConvertFrom-Json
foreach ($rootiqCase in $rootiqPlan.cases) {
    foreach ($rootiqFilename in @('metrics.parquet', 'inject_time.txt')) {
        $rootiqTarget = [IO.Path]::GetFullPath((Join-Path $rootiqProject "data\private\raw\$($rootiqCase.source_case)\$rootiqFilename"))
        if (-not $rootiqTarget.StartsWith($rootiqProject + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Download target escapes RootIQ.'
        }
        if (Test-Path -LiteralPath $rootiqTarget) { continue }
        New-Item -ItemType Directory -Path (Split-Path -Parent $rootiqTarget) -Force | Out-Null
        $rootiqUrl = "https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/$($rootiqPlan.dataset_revision)/$($rootiqCase.source_case)/$rootiqFilename"
        # Native Windows HTTP succeeded where curl's connections were reset.
        # Certificate validation remains enabled; no system settings are changed.
        Invoke-WebRequest -Uri $rootiqUrl -OutFile "$rootiqTarget.part" -UseBasicParsing -TimeoutSec 30
        Move-Item -LiteralPath "$rootiqTarget.part" -Destination $rootiqTarget
    }
}
& $rootiqPython -B (Join-Path $PSScriptRoot 'prepare_development_set.py')
if ($LASTEXITCODE -ne 0) { throw 'Development preparation failed.' }
