# Forge backup and restore

Forge's encrypted backup contains a PostgreSQL custom-format dump, the complete bare-Git data volume, the Compose `.env`, and a SHA-256 manifest. The backup script stops the API briefly so repository writes cannot race the two data snapshots. PostgreSQL and Git services remain independently deployable; no data migration is performed.

## Create an encrypted backup

Install [age](https://github.com/FiloSottile/age), set `AGE_RECIPIENT` to an `age1...` public recipient, and ensure Forge's PostgreSQL service is running. From the Forge repository in PowerShell:

```powershell
.
\backup.ps1
```

Optionally pass a destination path:

```powershell
.\backup.ps1 -Destination .\backups\forge-before-upgrade.zip.age
```

The script fails before stopping the API if `age`, a valid recipient, or `.env` is missing. It removes plaintext staging files in a `finally` block and restores the API to its original running state. Protect the backup directory with restrictive host ACLs, move encrypted output off-device, and retain the age private identity separately from the backup.

## Inspect an encrypted backup

Decrypt and extract to a new, restricted directory. Never extract over the live Compose data directories.

```powershell
$backup = Resolve-Path .\backups\forge-YYYYMMDD-HHMMSS.zip.age
age --decrypt --identity C:\secure\forge-backup-identity.txt --output .\backups\restore.zip $backup
Expand-Archive -LiteralPath .\backups\restore.zip -DestinationPath .\backups\restore-check
```

Check every entry in the manifest:

```powershell
$root = (Resolve-Path .\backups\restore-check).Path
Get-Content (Join-Path $root 'SHA256SUMS.txt') | ForEach-Object {
    if ($_ -match '^([0-9a-f]{64})  (.+)$') {
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root $Matches[2])).Hash.ToLowerInvariant()
        if ($actual -ne $Matches[1]) { throw "Checksum mismatch: $($Matches[2])" }
    } else { throw "Invalid checksum manifest entry: $_" }
}
```

Verify the Git archive with the maintenance image:

```powershell
docker compose --profile maintenance run --rm `
  -v "${PWD}/backups/restore-check:/restore:ro" `
  forge-maintenance verify-git /restore/forge-data.tar.gz
```

## Restore into disposable targets

Perform a restore rehearsal under a new Compose project and new named volumes. Do not use `docker compose down -v` on the live project.

1. Create a new Git volume and restore into its empty mount. `restore-git` refuses to overwrite a destination that already exists:

   ```powershell
   docker volume create forge_restore_git
   docker compose --profile maintenance run --rm `
     -v forge_restore_git:/restore `
     -v "${PWD}/backups/restore-check:/backup:ro" `
     forge-maintenance restore-git /backup/forge-data.tar.gz /restore/forge-data
   ```

2. Create a fresh PostgreSQL volume with a separate Compose project, using the recovered `forge.env` only as configuration. Start only the database, then load the dump into its newly initialized database:

   ```powershell
   docker compose -p forge-restore-check --env-file .\backups\restore-check\forge.env up -d --wait postgres
   docker compose -p forge-restore-check --env-file .\backups\restore-check\forge.env exec -T postgres `
     pg_restore --username=forge --dbname=forge --no-owner --no-acl /backups/restore-check/forge-db.dump
   ```

   If the recovered environment uses different database/user names, pass the values from `forge.env` instead. Confirm the restored database has the expected repository records, then mount the restored Git volume in a disposable API instance and clone a repository to verify object contents.

3. Keep the rehearsal volumes until validation is complete. Only after a separate change plan and verified backup should an operator choose a cutover. The rehearsal commands do not modify the existing Forge volumes.

Forge's Compose API now runs as UID 10001. On first startup, a one-shot permissions service recursively changes ownership of the `forge-data` volume, then records a marker so later starts avoid rescanning it. This keeps repository contents intact, but it changes filesystem ownership metadata and can take time for a large volume. Take and verify a backup before deploying this change to an existing Forge data volume; the disposable commissioning tests used fresh volumes only.

## Recovery limits

- The backup is briefly plaintext while it is assembled; host ACLs and disk encryption still matter.
- Age encryption is only useful if the private identity is recoverable independently.
- The PostgreSQL dump preserves the application database, not PostgreSQL cluster roles or global configuration.
- The included `.env` contains credentials and must remain encrypted and access-controlled.
- Retention, off-site replication, and restore time objectives are operator policies.
