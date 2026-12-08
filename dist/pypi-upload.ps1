# Uploads the built distributions of the package in the current directory to PyPI with a
# project-scoped token that never appears in the chat, the terminal scrollback or a file.
# Run from dist/pypi-mindwalk-investor-facts or dist/openbb-mindwalk after `uv build` and `uvx twine check dist/*`.
$ErrorActionPreference = "Stop"
if (-not (Test-Path "dist")) { Write-Host "No dist/ directory here. Run uv build first." -ForegroundColor Yellow; exit 1 }
$files = Get-ChildItem dist -Include *.whl, *.tar.gz -Recurse
if (-not $files) { Write-Host "Nothing to upload in dist/." -ForegroundColor Yellow; exit 1 }
Write-Host "Will upload:"; $files | ForEach-Object { Write-Host "  $($_.Name)" }
Write-Host "Paste the project-scoped PyPI token (it stays hidden), then press Enter:"
$secure = Read-Host -AsSecureString
$token = [System.Net.NetworkCredential]::new('', $secure).Password
if (-not $token.StartsWith('pypi-')) { Write-Host "That does not look like a PyPI token (expected it to start with pypi-). Nothing uploaded." -ForegroundColor Yellow; exit 1 }
$env:TWINE_USERNAME = "__token__"
$env:TWINE_PASSWORD = $token
try {
    uvx twine upload --non-interactive ($files | ForEach-Object { $_.FullName })
} finally {
    $env:TWINE_PASSWORD = $null; $env:TWINE_USERNAME = $null; $token = $null; $secure = $null
}
Write-Host ""
Write-Host "Token cleared from this shell. Delete it on pypi.org unless the next release is imminent."
