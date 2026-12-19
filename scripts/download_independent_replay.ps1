param([switch]$Benchmark)

# Fetch only metric files from the verified revision. Existing recordings stay untouched.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$project = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$python = Join-Path $project '.venv\Scripts\python.exe'
$runner = if ($Benchmark) { 'run_published_benchmark.py' } else { 'run_independent_replay.py' }
$plan = & $python -B (Join-Path $PSScriptRoot $runner) --download-plan
if ($LASTEXITCODE -ne 0) { throw 'Verify the frozen replay plan before downloading.' }
$roster = $plan | ConvertFrom-Json
$base = "https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/$($roster.dataset_revision)"
$count = 0
foreach ($name in $roster.source_cases) {
    $dest = Join-Path $project "data\private\raw\$name\metrics.parquet"
    if (Test-Path -LiteralPath $dest -PathType Leaf) { continue }
    $folder = Split-Path -Parent $dest
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $part = Join-Path $folder ([guid]::NewGuid().ToString('N') + '.part')
    try {
        $url = "$base/$name/metrics.parquet"
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $part -TimeoutSec 45
                & (Join-Path $PSScriptRoot 'check_parquet_download.ps1') -Path $part
                break
            } catch {
                if ($attempt -eq 3) { throw }
                Start-Sleep -Seconds $attempt
            }
        }
        [IO.File]::Move($part, $dest)
        $count++
        if ($count % 5 -eq 0) { Write-Output "Fetched $count new recordings." }
    } finally {
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part }
    }
}
Write-Output "Downloaded $count new RE3 metric files."
