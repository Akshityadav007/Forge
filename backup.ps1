param(
    [string]$Destination = "",
    [string]$AgeRecipient = $env:AGE_RECIPIENT
)

$ErrorActionPreference = "Stop"
$repoRoot = $PSScriptRoot
$backupRoot = Join-Path $repoRoot "backups"
$composeFile = Join-Path $repoRoot "compose.yaml"
$envFile = Join-Path $repoRoot ".env"

# Fail before touching service state if encryption or configuration is unavailable.
if (-not (Get-Command age -ErrorAction SilentlyContinue)) { throw "age is required; no services were stopped." }
if ([string]::IsNullOrWhiteSpace($AgeRecipient) -or $AgeRecipient -notmatch '^age1[0-9a-z]{20,}$') {
    throw "Set AGE_RECIPIENT to a valid age public recipient; no services were stopped."
}
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) { throw "Forge .env is missing; create it from .env.example first." }
if ([string]::IsNullOrWhiteSpace($Destination)) {
    $Destination = Join-Path $backupRoot ("forge-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".zip.age")
} elseif (-not [IO.Path]::IsPathRooted($Destination)) {
    $Destination = Join-Path $repoRoot $Destination
}
$Destination = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $Destination) { throw "Destination already exists: $Destination" }
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
$parent = Split-Path -Parent $Destination
New-Item -ItemType Directory -Path $parent -Force | Out-Null

$runId = [guid]::NewGuid().ToString("N")
$stageName = ".staging-$runId"
$stageHost = Join-Path $backupRoot $stageName
$stageContainer = "/backups/$stageName"
$tempZip = Join-Path $backupRoot (".forge-$runId.zip")
$tempEncrypted = Join-Path $parent (".forge-$runId.zip.age")
$apiWasRunning = $false
$apiStateChecked = $false

Push-Location $repoRoot
try {
    New-Item -ItemType Directory -Path $stageHost | Out-Null
    $apiIds = @(docker compose -f $composeFile --env-file $envFile ps --status running -q api)
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect Forge API state." }
    $apiWasRunning = $apiIds.Count -gt 0
    $apiStateChecked = $true
    $postgresIds = @(docker compose -f $composeFile --env-file $envFile ps --status running -q postgres)
    if ($LASTEXITCODE -ne 0 -or $postgresIds.Count -eq 0) { throw "Forge PostgreSQL must be running before backup." }

    # Quiesce writes so the PostgreSQL metadata and bare Git repositories correspond.
    if ($apiWasRunning) {
        docker compose -f $composeFile --env-file $envFile stop api
        if ($LASTEXITCODE -ne 0) { throw "Could not stop Forge API cleanly." }
    }

    $dumpCommand = 'pg_dump --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --format=custom --no-owner --no-acl > ''{0}/forge-db.dump''' -f $stageContainer
    docker compose -f $composeFile --env-file $envFile exec -T postgres sh -c $dumpCommand
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL dump failed." }
    docker compose -f $composeFile --env-file $envFile exec -T postgres pg_restore --list "$stageContainer/forge-db.dump"
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL dump verification failed." }
    docker compose -f $composeFile --env-file $envFile --profile maintenance run --rm forge-maintenance backup-git /data "$stageContainer/forge-data.tar.gz"
    if ($LASTEXITCODE -ne 0) { throw "Forge Git data backup failed." }

    Copy-Item -LiteralPath $envFile -Destination (Join-Path $stageHost "forge.env")
    $manifest = Get-ChildItem -LiteralPath $stageHost -File | Sort-Object Name | ForEach-Object {
        $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()
        "$hash  $($_.Name)"
    }
    [IO.File]::WriteAllLines((Join-Path $stageHost "SHA256SUMS.txt"), $manifest, [Text.Encoding]::ASCII)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($stageHost, $tempZip, [IO.Compression.CompressionLevel]::Optimal, $false)
    age --encrypt --recipient $AgeRecipient --output $tempEncrypted $tempZip
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $tempEncrypted) -or (Get-Item -LiteralPath $tempEncrypted).Length -eq 0) {
        throw "age encryption failed or produced an empty archive."
    }
    Move-Item -LiteralPath $tempEncrypted -Destination $Destination
    Write-Output "Encrypted Forge backup created: $Destination"
}
finally {
    if (Test-Path -LiteralPath $tempZip) { Remove-Item -LiteralPath $tempZip -Force }
    if (Test-Path -LiteralPath $tempEncrypted) { Remove-Item -LiteralPath $tempEncrypted -Force }
    if (Test-Path -LiteralPath $stageHost) { Remove-Item -LiteralPath $stageHost -Recurse -Force }
    if ($apiStateChecked -and $apiWasRunning) {
        docker compose -f $composeFile --env-file $envFile start api
        if ($LASTEXITCODE -ne 0) { Write-Error "Backup cleanup completed, but Forge API did not restart." }
    }
    Pop-Location
}
