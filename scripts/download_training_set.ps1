param(
    [ValidateSet('Training', 'Validation', 'Test')]
    [string]$Partition = 'Training'
)

# Fetch metrics for one verified partition. The pinned catalogue supplies injection times.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$project = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$python = Join-Path $project '.venv\Scripts\python.exe'
$prepare = Join-Path $PSScriptRoot "prepare_$($Partition.ToLowerInvariant())_set.py"
$json = & $python -B $prepare --download-plan
if ($LASTEXITCODE -ne 0) { throw "$Partition split verification failed." }
$plan = $json | ConvertFrom-Json
$count = 0
foreach ($name in $plan.source_cases) {
    $dest = Join-Path $project "data\private\raw\$name\metrics.parquet"
    if (Test-Path -LiteralPath $dest -PathType Leaf) { continue }
    $parent = Split-Path -Parent $dest
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $part = Join-Path $parent ([guid]::NewGuid().ToString('N') + '.part')
    $url = "https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/$($plan.dataset_revision)/$name/metrics.parquet"
    try {
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $part -TimeoutSec 45
                # Reject a partial transfer or HTTP success page before caching the file.
                $bytes = [IO.File]::ReadAllBytes($part)
                if ($bytes.Length -lt 12 -or [Text.Encoding]::ASCII.GetString($bytes, 0, 4) -ne 'PAR1' -or [Text.Encoding]::ASCII.GetString($bytes, $bytes.Length - 4, 4) -ne 'PAR1') {
                    throw 'Incomplete Parquet download.'
                }
                break
            } catch {
                if ($attempt -eq 3) { throw }
                Start-Sleep -Seconds $attempt
            }
        }
        if (-not (Test-Path -LiteralPath $dest)) { [IO.File]::Move($part, $dest) }
        $count++
        if (($count % 5) -eq 0) { Write-Output "Downloaded $count $Partition files." }
    } finally {
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part }
    }
}
& $python -B $prepare
if ($LASTEXITCODE -ne 0) { throw "$Partition preparation failed." }
& $python -B (Join-Path $PSScriptRoot 'create_scenario_split.py')
if ($LASTEXITCODE -ne 0) { throw 'Split audit refresh failed.' }
