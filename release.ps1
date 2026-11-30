<#
.SYNOPSIS
    Bump version, commit, tag and push to trigger the GitHub release workflow
.DESCRIPTION
    Usage: .\release.ps1
    Sets the version to today's date (yyyy.MM.dd), then pushes main and the tag
    together. The workflow creates a DRAFT release: download and check the build,
    add the release notes, then publish it by hand.
#>

param()

$ErrorActionPreference = 'Stop'

# --- root directory (PSScriptRoot is empty when invoked via some hosts) ---
$root = $PSScriptRoot
if (-not $root) {
    $root = (Get-Location).Path
}

# UTF-8 without BOM that rejects invalid bytes. Windows PowerShell 5.1 would
# otherwise use the system code page and corrupt non-ASCII text in these files.
$utf8 = New-Object System.Text.UTF8Encoding($false, $true)

# --- helpers ---
function Get-VersionedContent {
    param([string]$Path, [string]$Pattern, [string]$NewValue)
    $content = [System.IO.File]::ReadAllText($Path, $utf8)
    $regex = [regex]$Pattern
    $count = $regex.Matches($content).Count
    if ($count -ne 1) {
        throw "Expected exactly one version line in $Path, found $count"
    }
    return $regex.Replace($content, $NewValue)
}

# Only the exit code decides whether git failed. $ErrorActionPreference does not
# stop on a failing native command, and with 'Stop' a caller that redirects the
# output turns any text git writes to stderr into a terminating error.
function Invoke-Git {
    $ErrorActionPreference = 'Continue'
    & git -C $root @args
    if ($LASTEXITCODE -ne 0) {
        throw "git $($args -join ' ') failed (exit code $LASTEXITCODE)"
    }
}

function Get-GitText {
    return (Invoke-Git @args | Out-String).Trim()
}

function Test-StagedChanges {
    $ErrorActionPreference = 'Continue'
    & git -C $root diff --cached --quiet
    if ($LASTEXITCODE -eq 1) { return $true }
    if ($LASTEXITCODE -eq 0) { return $false }
    throw "git diff --cached failed (exit code $LASTEXITCODE)"
}

# --- main ---
# Gregorian digits even when Windows uses another calendar (Taiwan: year 115)
$new = (Get-Date).ToString('yyyy.MM.dd', [System.Globalization.CultureInfo]::InvariantCulture)
$tag = "v$new"

Write-Host "`nRelease: $new" -ForegroundColor Cyan
Write-Host "Tag: $tag`n" -ForegroundColor Cyan

# 1. Checks before anything is changed
$branch = Get-GitText rev-parse --abbrev-ref HEAD
if ($branch -ne 'main') {
    throw "Releases are made from main; the current branch is '$branch'"
}
$dirty = Get-GitText status --porcelain --untracked-files=no
if ($dirty) {
    throw "Commit or restore these changes first:`n$dirty"
}
Invoke-Git fetch --quiet origin main
if ((Get-GitText rev-parse HEAD) -ne (Get-GitText rev-parse FETCH_HEAD)) {
    throw 'HEAD differs from origin/main. Pull or push first.'
}
if (Get-GitText tag --list $tag) {
    throw "Tag $tag already exists locally"
}
if (Get-GitText ls-remote --tags origin "refs/tags/$tag") {
    throw "Tag $tag already exists on origin"
}

# 2. Build both new files first, so a problem in one leaves both untouched
$initPy = Join-Path $root 'src\ytdlp_gui\__init__.py'
$toml = Join-Path $root 'pyproject.toml'
$initContent = Get-VersionedContent -Path $initPy -Pattern '__version__\s*=\s*"[^"]*"' -NewValue "__version__ = `"$new`""
$tomlContent = Get-VersionedContent -Path $toml -Pattern '(?m)^version\s*=\s*"[^"]*"' -NewValue "version = `"$new`""

$committed = $false
try {
    [System.IO.File]::WriteAllText($initPy, $initContent, $utf8)
    Write-Host "  Updated: $initPy"
    [System.IO.File]::WriteAllText($toml, $tomlContent, $utf8)
    Write-Host "  Updated: $toml"

    # 3. Commit (skipped when the version already is today's)
    Invoke-Git add $initPy $toml
    if (Test-StagedChanges) {
        Write-Host "`n  Committing..."
        Invoke-Git commit -m "chore(release): $tag"
        $committed = $true
    } else {
        Write-Host "`n  Version is already $new; tagging the current commit"
    }
} catch {
    Write-Host "`nNo release commit was made and nothing was pushed." -ForegroundColor Yellow
    Write-Host "  To undo the version change:"
    Write-Host "  git restore --staged --worktree -- src/ytdlp_gui/__init__.py pyproject.toml"
    throw
}

# 4. Tag (annotated)
try {
    Write-Host "  Tagging $tag..."
    Invoke-Git tag -a $tag -m "Release $tag"
} catch {
    Write-Host "`nThe tag was not created and nothing was pushed." -ForegroundColor Yellow
    if ($committed) {
        Write-Host "  To remove the release commit from this computer:"
        Write-Host "  git reset --keep HEAD~1"
    }
    throw
}

# 5. Push the commit and the tag together, or neither. --no-follow-tags keeps
# older local tags (each v* tag would start another release) on this computer.
try {
    Write-Host "  Pushing main and $tag..."
    Invoke-Git push --atomic --no-follow-tags origin main "refs/tags/$tag"
} catch {
    Write-Host "`nPush reported a failure. First check whether origin received the tag:" -ForegroundColor Yellow
    Write-Host "  git ls-remote --tags origin refs/tags/$tag"
    Write-Host "If that prints a line, the release WAS pushed: do not undo anything."
    Write-Host "If it prints nothing, either retry:"
    Write-Host "  git push --atomic --no-follow-tags origin main refs/tags/$tag"
    Write-Host "or undo on this computer:"
    Write-Host "  git tag -d $tag"
    if ($committed) {
        Write-Host "  git reset --keep HEAD~1"
    }
    throw
}

Write-Host "`nPushed $tag." -ForegroundColor Green
Write-Host "  CI is building on: https://github.com/DreamOver9183/EzMusicDL/actions" -ForegroundColor Cyan
Write-Host "  A DRAFT release will appear at: https://github.com/DreamOver9183/EzMusicDL/releases" -ForegroundColor Cyan
Write-Host "  Check the build, add the release notes, then publish it by hand.`n"
