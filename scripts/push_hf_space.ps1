param(
    [Parameter(Mandatory = $true)]
    [string]$SpaceRepo
)

$ErrorActionPreference = "Stop"

if ($SpaceRepo -notmatch "^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$") {
    throw "SpaceRepo must be formatted as '<hf-username>/<space-name>', got: $SpaceRepo"
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$StageDir = Join-Path ([System.IO.Path]::GetTempPath()) ("reposage-hf-" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))

Write-Host "Staging Hugging Face Space files in $StageDir..."
New-Item -ItemType Directory -Path $StageDir | Out-Null

try {
    Copy-Item -Path (Join-Path $RepoRoot "backend\app") -Destination (Join-Path $StageDir "app") -Recurse
    Copy-Item -Path (Join-Path $RepoRoot "backend\pyproject.toml") -Destination (Join-Path $StageDir "pyproject.toml")
    Copy-Item -Path (Join-Path $RepoRoot "backend\Dockerfile.hf") -Destination (Join-Path $StageDir "Dockerfile")
    Copy-Item -Path (Join-Path $RepoRoot "deploy\huggingface\README.md") -Destination (Join-Path $StageDir "README.md")

    # Strip any local caches or secrets defensively
    Get-ChildItem -Path $StageDir -Recurse -Force -Include "__pycache__", "*.pyc", ".env", ".env.*" |
        Where-Object { $_.Name -ne ".env.example" } |
        Remove-Item -Recurse -Force

    Push-Location $StageDir
    try {
        git init -b main | Out-Null
        git add .
        git commit -m "Deploy RepoSage API to Hugging Face Spaces" | Out-Null
        $RemoteUrl = "https://huggingface.co/spaces/$SpaceRepo"
        Write-Host "Pushing to $RemoteUrl (use your Hugging Face username and a Write access token if prompted)..."
        git push --force $RemoteUrl main
        if ($LASTEXITCODE -ne 0) {
            throw "git push failed with exit code $LASTEXITCODE"
        }
        Write-Host "Done! Watch your Space build at: $RemoteUrl"
    } finally {
        Pop-Location
    }
} finally {
    if (Test-Path $StageDir) {
        Remove-Item -Path $StageDir -Recurse -Force
    }
}
