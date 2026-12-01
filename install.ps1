# Resume Agent installer for Windows. Double-click install.bat, which runs this file.
# (Mac and Linux: install.command, which runs install.sh.)
#
#   install.bat                list what is missing, ask once, install it, start the app
#   install.bat --yes          the same, without the question
#   install.bat --dry-run      print exactly what would run and change nothing (no log file either)
#   install.bat --prefix DIR   test install: uv, Python, the venv, TinyTeX and the shortcut all go under DIR
#   install.bat --no-start     do not open the app at the end
#
# What it installs, in order, each only when it is missing (so running it again is safe, and is also how the
# app is updated): uv -> Python and this app's packages in .venv -> Git for Windows (Claude Code runs its
# commands through Git Bash) -> Claude Code -> TinyTeX (LaTeX) and the few LaTeX packages the templates need
# -> then it walks you through signing in to Claude and trusting this folder, puts a "Resume Agent" shortcut
# on the Desktop, and starts the app.
#
# Versions come from install\manifest.toml and nowhere else. Everything is installed for the current user.
# Only Git for Windows may show a Windows permission prompt, and only if a per-user install is not possible.
# Your data is never read, moved or deleted by this script: it does not open the two data folders at all.
# What it did is written to install.log.
#
# --prefix notes: Claude Code and Git for Windows install per user or per computer, not into a folder, so
# under --prefix they are used if already present and otherwise skipped; signing in, the trust prompt and
# starting the app are skipped too. To make the app use a test install, set RESUME_AGENT_PREFIX to DIR.
#
# Keep this file plain ASCII with Windows line endings. Windows PowerShell 5.1 reads a script that has no
# byte-order mark as ANSI, so any other character could break it. Written for PowerShell 5.1 and newer.

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

$ScriptPath = $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptPath
$StartDir = (Get-Location).Path
$ManifestPath = Join-Path $Root 'install\manifest.toml'
$Log = Join-Path $Root 'install.log'
$StartBat = Join-Path $Root 'start.bat'

# ---------------------------------------------------------------- options
$DryRun = $false
$Yes = $false
$NoStart = $false
$Prefix = ''
for ($i = 0; $i -lt $args.Count; $i++) {
    $a = [string]$args[$i]
    if ($a -match '^(--dry-run|-DryRun)$') { $DryRun = $true }
    elseif ($a -match '^(--yes|-y|-Yes)$') { $Yes = $true }
    elseif ($a -match '^(--no-start|-NoStart)$') { $NoStart = $true }
    elseif ($a -match '^--prefix=(.+)$') { $Prefix = $Matches[1] }
    elseif ($a -match '^(--prefix|-Prefix)$') {
        $i++
        if ($i -ge $args.Count) { Write-Host '--prefix needs a folder'; exit 2 }
        $Prefix = [string]$args[$i]
    }
    elseif ($a -match '^(-h|--help|-Help|/\?)$') {
        foreach ($line in [IO.File]::ReadAllLines($ScriptPath)) {
            if ($line -notmatch '^#') { break }
            Write-Host ($line -replace '^# ?', '')
        }
        exit 0
    }
    else { Write-Host ('Unknown option: {0} (try --help)' -f $a); exit 2 }
}
if ($Prefix -and -not [IO.Path]::IsPathRooted($Prefix)) { $Prefix = Join-Path $StartDir $Prefix }
Set-Location -LiteralPath $Root
if (-not (Test-Path -LiteralPath $ManifestPath)) {
    Write-Host 'install\manifest.toml is missing; download the whole folder again.'
    exit 1
}

# ---------------------------------------------------------------- small helpers
$script:Failed = @()
$script:Need = 0

function Say([string]$Text = '') {
    Write-Host $Text
    if (-not $DryRun) { Add-Content -LiteralPath $Log -Value $Text -Encoding UTF8 }
}

function Step([string]$Text) { Say ''; Say ('== {0}' -f $Text) }
function Good([string]$Text) { Say ('   ok: {0}' -f $Text) }
function Fail([string]$Text) { Say ('   PROBLEM: {0}' -f $Text); $script:Failed += $Text }

function Plan([string]$Mark, [string]$Text) {
    Say ('  {0,-9} {1}' -f $Mark, $Text)
    if ($Mark -eq '[install]') { $script:Need++ }
}

# Get-Manifest PATH -> a table: 'section.key' = value without quotes; a list ["a", "b"] becomes: a b
function Get-Manifest([string]$Path) {
    $data = @{}
    $section = ''
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        if ($t -match '^\[([A-Za-z0-9_.]+)\]$') { $section = $Matches[1]; continue }
        if ($t -match '^([A-Za-z0-9_]+)\s*=\s*(.*)$') {
            $key = $Matches[1]
            $value = $Matches[2] -replace '[\[\]",]', ' '
            $value = ($value -replace '\s+', ' ').Trim()
            $data[('{0}.{1}' -f $section, $key)] = $value
        }
    }
    return $data
}

function Format-Arg([string]$Value) {
    if ($Value -eq '' -or $Value -match '[\s"|&;()]') { return ('"{0}"' -f $Value) }
    return $Value
}

function Format-Command([string]$Exe, [string[]]$Arguments) {
    $parts = @(Format-Arg $Exe)
    foreach ($argument in $Arguments) { $parts += (Format-Arg $argument) }
    return ($parts -join ' ')
}

# Run EXE ARGUMENTS [ENVIRONMENT]: show the command, then run it; its output goes to the screen and to
# install.log. Returns $true when it ended with exit code 0. With --dry-run it is only shown.
# Always use the answer ($ok = Run ...), or PowerShell prints it.
function Run([string]$Exe, [string[]]$Arguments = @(), [hashtable]$Environment = @{}) {
    $shown = Format-Command $Exe $Arguments
    foreach ($name in $Environment.Keys) { $shown = ('$env:{0} = "{1}"; ' -f $name, $Environment[$name]) + $shown }
    if ($DryRun) { Say ('   would run: {0}' -f $shown); return $true }
    Say ('   > {0}' -f $shown)
    $saved = @{}
    foreach ($name in $Environment.Keys) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, [string]$Environment[$name], 'Process')
    }
    $code = 1
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object {
            $text = [string]$_
            Write-Host $text
            Add-Content -LiteralPath $Log -Value $text -Encoding UTF8
        }
        $code = $LASTEXITCODE
    }
    catch {
        Say ('   (could not run it: {0})' -f $_.Exception.Message)
        $code = 1
    }
    finally {
        foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    }
    return ($code -eq 0)
}

# Run-Tty EXE ARGUMENTS: the same for a step that needs your keyboard and screen (signing in), so nothing is
# captured. It gives no answer back: check the result afterwards.
function Run-Tty([string]$Exe, [string[]]$Arguments = @()) {
    $shown = Format-Command $Exe $Arguments
    if ($DryRun) { Say ('   would run: {0}' -f $shown); return }
    Say ('   > {0}' -f $shown)
    try { & $Exe @Arguments }
    catch { Say ('   (could not run it: {0})' -f $_.Exception.Message) }
}

function Test-VersionGe([string]$Have, [string]$Need) {
    try { return ([version]$Have -ge [version]$Need) } catch { return $false }
}

# ---------------------------------------------------------------- what to install (install\manifest.toml)
$M = Get-Manifest $ManifestPath
$UvVersion = $M['uv.version']
$PyVersion = $M['python.version']
$ClaudeVersion = $M['claude_code.version']
$ClaudeMin = $M['claude_code.min_version']
$GitId = $M['git.winget_id']
$GitVersion = $M['git.version']
$TexVersion = $M['tinytex.version']
$TexBundle = $M['tinytex.bundle']
$TexPackages = @(([string]$M['tinytex.packages']) -split ' ' | Where-Object { $_ })
$TexFiles = @(([string]$M['tinytex.files']) -split ' ' | Where-Object { $_ })
foreach ($value in @($UvVersion, $PyVersion, $ClaudeVersion, $ClaudeMin, $GitId, $TexVersion, $TexBundle)) {
    if (-not $value) { Write-Host 'install\manifest.toml could not be read (a value is empty).'; exit 1 }
}
if ($TexPackages.Count -eq 0 -or $TexFiles.Count -eq 0) {
    Write-Host 'install\manifest.toml could not be read (the LaTeX lists are empty).'
    exit 1
}

# ---------------------------------------------------------------- where things go
$UvEnv = @{}
if ($Prefix) {
    $Venv = Join-Path $Prefix 'venv'
    $Desktop = Join-Path $Prefix 'Desktop'
    $TexRoots = @((Join-Path $Prefix 'TinyTeX'))
    $UvEnv['UV_PYTHON_INSTALL_DIR'] = (Join-Path $Prefix 'python')
    $UvEnv['UV_CACHE_DIR'] = (Join-Path $Prefix 'cache')
}
else {
    $Venv = Join-Path $Root '.venv'
    $Desktop = [Environment]::GetFolderPath('Desktop')
    # TinyTeX goes to %APPDATA%, or to %ProgramData% when the user folder has a space or an accent in its name.
    $TexRoots = @((Join-Path $env:APPDATA 'TinyTeX'), (Join-Path $env:ProgramData 'TinyTeX'))
}
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$RaExe = Join-Path $Venv 'Scripts\ra.exe'
$Shortcut = Join-Path $Desktop 'Resume Agent.lnk'

# ---------------------------------------------------------------- is it already here? (a path, or '')
function Find-OnPath([string]$Name) {
    $found = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    return ''
}

function Find-Uv {
    if ($Prefix) {
        $candidate = Join-Path $Prefix 'bin\uv.exe'
        if (Test-Path -LiteralPath $candidate) { return $candidate }
        return ''
    }
    $onPath = Find-OnPath 'uv'
    if ($onPath) { return $onPath }
    $candidate = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    return ''
}

function Test-Venv {
    if (-not (Test-Path -LiteralPath $VenvPy)) { return $false }
    try {
        & $VenvPy -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' *> $null
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
}

function Find-Claude {
    $onPath = Find-OnPath 'claude'
    if ($onPath) { return $onPath }
    $candidate = Join-Path $env:USERPROFILE '.local\bin\claude.exe'
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    return ''
}

function Get-ClaudeVersion([string]$Claude) {
    if (-not $Claude -or -not (Test-Path -LiteralPath $Claude)) { return '' }
    $first = ''
    try { $first = [string](& $Claude --version 2>$null | Select-Object -First 1) } catch { $first = '' }
    if ($first -match '^(\d+\.\d+\.\d+)') { return $Matches[1] }
    return ''
}

# Git for Windows' bash.exe. (Not "bash" on PATH: that can be the Windows Subsystem for Linux.)
function Find-GitBash {
    $candidates = @()
    if ($env:CLAUDE_CODE_GIT_BASH_PATH) { $candidates += $env:CLAUDE_CODE_GIT_BASH_PATH }
    $git = Find-OnPath 'git'
    if ($git) { $candidates += (Join-Path (Split-Path -Parent (Split-Path -Parent $git)) 'bin\bash.exe') }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Git\bin\bash.exe') }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Git\bin\bash.exe') }
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Git\bin\bash.exe') }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
    }
    return ''
}

function Find-Pdflatex {
    foreach ($texRoot in $TexRoots) {
        if (-not $texRoot) { continue }
        $hit = Get-ChildItem -Path (Join-Path $texRoot 'bin\*\pdflatex.exe') -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    if ($Prefix) { return '' }          # a test install only counts what is inside its own folder
    return (Find-OnPath 'pdflatex')
}

# Get-MissingTexFiles PDFLATEX -> the template files this LaTeX cannot find ('' = complete)
function Get-MissingTexFiles([string]$Pdflatex) {
    $kpsewhich = Join-Path (Split-Path -Parent $Pdflatex) 'kpsewhich.exe'
    $missing = @()
    foreach ($file in $TexFiles) {
        $found = ''
        try { $found = [string](& $kpsewhich $file 2>$null | Select-Object -First 1) } catch { $found = '' }
        if (-not $found) { $missing += $file }
    }
    return ($missing -join ' ')
}

# Asked without any API key in the way, exactly as the app asks.
function Test-SignedIn([string]$Claude) {
    if (-not $Claude -or -not (Test-Path -LiteralPath $Claude)) { return $false }
    $saved = @{}
    foreach ($name in @('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN')) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    try {
        & $Claude auth status *> $null
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
    finally {
        foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    }
}

function Test-Trusted {
    if (-not (Test-Venv)) { return $false }
    try {
        & $VenvPy -m web.system --check trusted *> $null
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
}

# The shortcut is there and points at this folder (a moved folder gets a fresh shortcut).
function Test-Shortcut {
    if (-not (Test-Path -LiteralPath $Shortcut)) { return $false }
    try {
        $shell = New-Object -ComObject WScript.Shell
        return ($shell.CreateShortcut($Shortcut).TargetPath -eq $StartBat)
    }
    catch { return $false }
}

# ---------------------------------------------------------------- 1. look, list, ask once
if (-not $DryRun) {
    if ($Prefix) { New-Item -ItemType Directory -Force -Path $Prefix | Out-Null }
    Add-Content -LiteralPath $Log -Encoding UTF8 -Value @(
        '',
        '==================================================================',
        ('Resume Agent installer  {0}  Windows {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), [Environment]::OSVersion.Version),
        ('options: yes={0} prefix={1} no-start={2}' -f $Yes, $Prefix, $NoStart)
    )
}

Say 'Resume Agent setup'
Say ('Folder: {0}' -f $Root)
if ($DryRun) { Say '(--dry-run: nothing will be changed; the commands below are what a real run would use)' }
if ($Prefix) { Say ('(--prefix: a test install under {0})' -f $Prefix) }
Say ''

$Uv = Find-Uv
$GitBash = Find-GitBash
$Winget = Find-OnPath 'winget'
$Claude = Find-Claude
$Pdflatex = Find-Pdflatex

if ($Uv) { Plan '[ok]' ('uv, which installs Python and packages ({0})' -f $Uv) }
else { Plan '[install]' ('uv {0}, which installs Python and packages (from astral.sh)' -f $UvVersion) }

if (Test-Venv) { Plan '[ok]' ('Python for this app ({0})' -f $Venv) }
else { Plan '[install]' ('Python {0} for this app only, in {1}' -f $PyVersion, $Venv) }
Plan '[update]' "the app's own packages and the 'ra' command"

if ($GitBash) { Plan '[ok]' ('Git for Windows ({0})' -f $GitBash) }
elseif ($Prefix) { Plan '[skip]' 'Git for Windows is not installed, and it cannot be installed into a test folder' }
else { Plan '[install]' 'Git for Windows, which Claude Code uses to run commands (with winget; Windows may ask for permission)' }

if (-not $Claude) {
    if ($Prefix) { Plan '[skip]' 'Claude Code is not installed, and it cannot be installed into a test folder' }
    else { Plan '[install]' ('Claude Code {0} (from claude.ai)' -f $ClaudeVersion) }
}
elseif (Test-VersionGe (Get-ClaudeVersion $Claude) $ClaudeMin) { Plan '[ok]' ('Claude Code {0}' -f (Get-ClaudeVersion $Claude)) }
else { Plan '[install]' ('a newer Claude Code (this one is {0}; {1} or newer is needed)' -f (Get-ClaudeVersion $Claude), $ClaudeMin) }

if (-not $Pdflatex) {
    Plan '[install]' ('LaTeX: TinyTeX {0}, about 100 MB, in {1} (from github.com/rstudio/tinytex-releases)' -f $TexVersion, $TexRoots[0])
}
else {
    $texMissing = Get-MissingTexFiles $Pdflatex
    if (-not $texMissing) { Plan '[ok]' ('LaTeX ({0})' -f $Pdflatex) }
    else { Plan '[install]' ('LaTeX packages missing from {0}: {1}' -f $Pdflatex, $texMissing) }
}

if ($Prefix) { Plan '[skip]' 'signing in to Claude and trusting this folder (not part of a test install)' }
else {
    if (Test-SignedIn $Claude) { Plan '[ok]' 'signed in to Claude' }
    else { Plan '[you]' 'sign in to Claude: a browser page opens, and you need a paid Claude plan (Pro or Max)' }
    if (Test-Trusted) { Plan '[ok]' 'this folder is trusted by Claude Code' }
    else { Plan '[you]' 'tell Claude Code you trust this folder (one question, asked once)' }
}

if (Test-Shortcut) { Plan '[ok]' ('Desktop shortcut ({0})' -f $Shortcut) }
else { Plan '[install]' ('a "Resume Agent" shortcut: {0}' -f $Shortcut) }

Say ''
Say 'Everything is installed for you only. Your resume data in this folder is not touched.'
if (-not $DryRun -and -not $Yes -and $script:Need -gt 0) {
    $answer = Read-Host 'Install what is missing now? [Y/n]'
    if ($answer -match '^\s*(n|no)\s*$') { Say 'Nothing was changed.'; exit 0 }
}

# ---------------------------------------------------------------- 2. uv (brings its own Python)
Step 'uv'
if ($Uv) { Good ('already here ({0})' -f $Uv) }
else {
    # Official: powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    # A version goes in the URL. Source: https://docs.astral.sh/uv/getting-started/installation/#standalone-installer
    # A test install must not touch the user's PATH: UV_UNMANAGED_INSTALL. Source: https://docs.astral.sh/uv/reference/installer/
    $uvInstallEnv = @{}
    if ($Prefix) { $uvInstallEnv['UV_UNMANAGED_INSTALL'] = (Join-Path $Prefix 'bin') }
    $ok = Run 'powershell' @('-ExecutionPolicy', 'ByPass', '-c', ('irm https://astral.sh/uv/{0}/install.ps1 | iex' -f $UvVersion)) $uvInstallEnv
    $Uv = Find-Uv
    if ($DryRun) {
        if ($Prefix) { $Uv = Join-Path $Prefix 'bin\uv.exe' } else { $Uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe' }
    }
    elseif ($Uv) { Good ('installed ({0})' -f $Uv) }
    else { Fail 'uv could not be installed. Check the internet connection and run the installer again.' }
}

# ---------------------------------------------------------------- 3. Python and the app's packages
Step "Python and the app's packages"
$PackagesOk = $false
if (-not $Uv) { Fail 'skipped: this step needs uv' }
else {
    if (Test-Venv) { Good ('Python is already here ({0})' -f $Venv) }
    elseif ((Test-Path -LiteralPath $Venv) -and -not $DryRun) {
        Fail ('{0} exists but its Python does not work (or is older than 3.11). Move that folder to the Recycle Bin and run the installer again.' -f $Venv)
    }
    else {
        # Official: uv venv --python 3.x ("if unavailable, uv will download Python for you").
        # Source: https://docs.astral.sh/uv/pip/environments/
        $ok = Run $Uv @('venv', '--python', $PyVersion, $Venv) $UvEnv
    }
    if ($DryRun -or (Test-Venv)) {
        # Editable install of this folder: it creates the `ra` command. Run every time: this is the update path.
        # Source: https://docs.astral.sh/uv/pip/environments/ (--python picks the environment to install into)
        $ok = Run $Uv @('pip', 'install', '--python', $VenvPy, '-e', '.') $UvEnv
        if (-not $ok) { Fail "the app's packages could not be installed (see install.log). If Resume Agent is open, close its window first and run the installer again." }
        elseif ($DryRun) { $PackagesOk = $true }
        else {
            $raWorks = $false
            try { & $RaExe --help *> $null; $raWorks = ($LASTEXITCODE -eq 0) } catch { $raWorks = $false }
            if ($raWorks) { $PackagesOk = $true; Good "packages are in place and the 'ra' command works" }
            else { Fail "the packages were installed but the 'ra' command does not start" }
        }
    }
}

# ---------------------------------------------------------------- 4. Git for Windows (Git Bash)
Step 'Git for Windows'
if ($GitBash) { Good ('already here ({0})' -f $GitBash) }
elseif ($Prefix) { Say '   skipped: Git for Windows does not install into a test folder' }
elseif (-not $Winget -and -not $DryRun) {
    Fail 'winget (the Windows package installer) is not on this computer. Install "Git for Windows" from https://git-scm.com/install/windows with its default choices, then run this installer again.'
}
else {
    # Official: winget install --id Git.Git -e --source winget     Source: https://git-scm.com/install/windows
    # --scope, --version and the two --accept flags: https://learn.microsoft.com/en-us/windows/package-manager/winget/install
    # Per user first (no administrator rights). If that is not possible, for all users: Windows then asks.
    $gitArgs = @('install', '--id', $GitId, '-e', '--source', 'winget')
    if ($GitVersion) { $gitArgs += @('--version', $GitVersion) }
    $gitAccept = @('--accept-package-agreements', '--accept-source-agreements')
    $ok = Run 'winget' ($gitArgs + @('--scope', 'user') + $gitAccept)
    $GitBash = Find-GitBash
    if ($DryRun) { Say '   and only if that did not work:' }
    if ($DryRun -or -not $GitBash) {
        if (-not $DryRun) { Say '   A per-user install was not possible. Trying for all users: Windows may ask for permission.' }
        $ok = Run 'winget' ($gitArgs + @('--scope', 'machine') + $gitAccept)
        $GitBash = Find-GitBash
    }
    if ($DryRun) { }
    elseif ($GitBash) { Good ('installed ({0})' -f $GitBash) }
    else { Fail 'Git for Windows could not be installed. Install it from https://git-scm.com/install/windows with its default choices, then run this installer again.' }
}

# ---------------------------------------------------------------- 5. Claude Code
Step 'Claude Code'
if (-not $Claude -and $Prefix) { Say '   skipped: Claude Code installs per user, not into a test folder' }
elseif (-not $Claude) {
    # Official native installer; a version number after the script installs that version:
    #   & ([scriptblock]::Create((irm https://claude.ai/install.ps1))) 2.1.89
    # Source: https://code.claude.com/docs/en/setup#install-a-specific-version
    # It runs in its own PowerShell, because that script ends its PowerShell when something goes wrong.
    $ok = Run 'powershell' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', ('& ([scriptblock]::Create((irm https://claude.ai/install.ps1))) {0}' -f $ClaudeVersion))
    $Claude = Find-Claude
    if ($DryRun) { $Claude = Join-Path $env:USERPROFILE '.local\bin\claude.exe' }
    elseif ($Claude) { Good ('installed: {0} ({1})' -f (Get-ClaudeVersion $Claude), $Claude) }
    else { Fail 'Claude Code could not be installed. Check the internet connection and run the installer again.' }
}
elseif (Test-VersionGe (Get-ClaudeVersion $Claude) $ClaudeMin) { Good ('already here: {0} ({1})' -f (Get-ClaudeVersion $Claude), $Claude) }
else {
    # Source: https://code.claude.com/docs/en/setup#update-manually
    $ok = Run $Claude @('update')
    if ($DryRun) { }
    elseif (Test-VersionGe (Get-ClaudeVersion $Claude) $ClaudeMin) { Good ('updated: {0}' -f (Get-ClaudeVersion $Claude)) }
    else { Fail ("Claude Code is still older than {0}. Run 'claude update' yourself, then run the installer again." -f $ClaudeMin) }
}

# ---------------------------------------------------------------- 6. LaTeX (TinyTeX) and the template packages
Step 'LaTeX'
if ($Pdflatex) { Good ('already here ({0})' -f $Pdflatex) }
elseif ($Prefix -and $env:APPDATA -and (Test-Path -LiteralPath (Join-Path $env:APPDATA 'TinyTeX'))) {
    # TinyTeX's installer always removes %APPDATA%\TinyTeX first, wherever it then installs to.
    Fail ("skipped: TinyTeX's own installer would remove the TinyTeX already in {0}, so a test install is not safe on this computer." -f $env:APPDATA)
}
else {
    # Official: save https://tinytex.yihui.org/install-bin-windows.bat and run it. That file does these same
    # two things: download install-bin-windows.ps1 with curl.exe, then run it with -ExecutionPolicy Bypass.
    # Source: https://yihui.org/tinytex/#installation
    # TINYTEX_VERSION and TINYTEX_INSTALLER choose the release and the bundle: https://github.com/rstudio/tinytex-releases#releases
    # TINYTEX_DIR (test installs only) is read by the script itself: https://tinytex.yihui.org/install-bin-windows.ps1
    $texScript = Join-Path $env:TEMP 'install-bin-windows.ps1'
    $texEnv = @{ 'TINYTEX_VERSION' = $TexVersion; 'TINYTEX_INSTALLER' = $TexBundle }
    if ($Prefix) { $texEnv['TINYTEX_DIR'] = $Prefix }
    $ok = Run 'curl.exe' @('-fsSL', '-o', $texScript, 'https://tinytex.yihui.org/install-bin-windows.ps1')
    if ($ok) { $ok = Run 'powershell' @('-ExecutionPolicy', 'Bypass', '-File', $texScript) $texEnv }
    if (-not $DryRun) { Remove-Item -LiteralPath $texScript -Force -ErrorAction SilentlyContinue }
    $Pdflatex = Find-Pdflatex
    if ($DryRun) { }
    elseif ($Pdflatex) { Good ('installed ({0})' -f $Pdflatex) }
    else { Fail 'LaTeX could not be installed. It is the biggest download; run the installer again and it carries on from this step.' }
}

if ($DryRun -and -not $Pdflatex) {
    # Source: https://yihui.org/tinytex/#maintenance (tlmgr install)
    Say ('   would run: "{0}\bin\windows\tlmgr.bat" install {1}    (only if a file from the manifest is missing)' -f $TexRoots[0], ($TexPackages -join ' '))
}
elseif ($Pdflatex) {
    $texMissing = Get-MissingTexFiles $Pdflatex
    if (-not $texMissing) { Good 'every LaTeX package the templates need is there' }
    elseif ($Pdflatex -like '*TinyTeX*') {
        # Source: https://yihui.org/tinytex/#maintenance (tlmgr install)
        $tlmgr = Join-Path (Split-Path -Parent $Pdflatex) 'tlmgr.bat'
        $ok = Run $tlmgr (@('install') + $TexPackages)
        $texMissing = Get-MissingTexFiles $Pdflatex
        if ($DryRun) { }
        elseif (-not $texMissing) { Good 'LaTeX packages added' }
        else { Fail ('LaTeX is still missing: {0}. Run the installer again; if it keeps failing, send install.log.' -f $texMissing) }
    }
    else {
        Fail ('your own LaTeX ({0}) is missing: {1}. This installer does not change a LaTeX it did not install. Add them with its own package manager.' -f $Pdflatex, $texMissing)
    }
}

# ---------------------------------------------------------------- 7. things only you can do: sign in, trust this folder
Step 'Sign in to Claude'
if ($Prefix) { Say '   skipped (test install)' }
elseif (-not $Claude) { Fail 'skipped: Claude Code is not installed' }
elseif (Test-SignedIn $Claude) { Good 'already signed in' }
else {
    Say '   A browser page opens. Sign in with your own Claude account (a paid plan: Pro or Max), then come back here.'
    # Source: https://code.claude.com/docs/en/cli-reference (claude auth status exits 0 when signed in; claude auth login)
    Run-Tty $Claude @('auth', 'login')
    if ($DryRun) { }
    elseif (Test-SignedIn $Claude) { Good 'signed in' }
    else { Fail "still not signed in. Open PowerShell, run 'claude auth login', then start the app." }
}

Step 'Trust this folder'
if ($Prefix) { Say '   skipped (test install)' }
elseif (-not $Claude -or -not $PackagesOk) { Say "   skipped for now: the app's first screen shows how" }
elseif (Test-Trusted) { Good 'already trusted' }
else {
    Say "   Claude Code only uses a folder's permission list after you say you trust the folder."
    Say '   Nobody can answer that for you, so Claude Code opens now and asks:'
    Say '     1. Choose "Yes, I trust this folder" (it may first ask about colours: pick any).'
    Say '     2. Then type /exit and press Enter to come back here.'
    if (-not $DryRun -and -not $Yes) { $null = Read-Host '   Press Enter to open Claude Code' }
    # Source: https://code.claude.com/docs/en/permissions#project-allow-rules-and-workspace-trust
    Set-Location -LiteralPath $Root
    Run-Tty $Claude @()
    if ($DryRun) { }
    elseif (Test-Trusted) { Good 'trusted' }
    else { Fail "this folder is not trusted yet. The app's first screen shows how to do it." }
}

# ---------------------------------------------------------------- 8. Desktop shortcut
Step 'Desktop shortcut'
if (Test-Shortcut) { Good ('already here ({0})' -f $Shortcut) }
elseif ($DryRun) { Say ('   would create: {0}  (a shortcut that runs {1})' -f $Shortcut, $StartBat) }
else {
    try {
        if (-not (Test-Path -LiteralPath $Desktop)) { New-Item -ItemType Directory -Force -Path $Desktop | Out-Null }
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($Shortcut)
        $link.TargetPath = $StartBat
        $link.WorkingDirectory = $Root
        $link.Description = 'Start Resume Agent'
        $link.Save()
    }
    catch { Say ('   (could not write it: {0})' -f $_.Exception.Message) }
    if (Test-Shortcut) { Good ('made: {0}' -f $Shortcut) }
    else { Fail ('the Desktop shortcut could not be made. Start the app with {0}' -f $StartBat) }
}

# ---------------------------------------------------------------- 9. what is the state now, and start
Say ''
Say '== Result'
$checkEnv = @{}
if ($Prefix) { $checkEnv['RESUME_AGENT_PREFIX'] = $Prefix }
if ($DryRun) {
    $ok = Run $VenvPy @('-m', 'web.system') $checkEnv
    Say '      (lists what works and what still needs you)'
    $ok = Run $VenvPy @('-m', 'web.system', '--pdf') $checkEnv
    Say '      (builds a small test PDF, to prove LaTeX really works)'
    Say '   Dry run finished. Nothing was changed.'
    if (-not $Prefix -and -not $NoStart) { Say ('   A real run would end by starting the app: {0}' -f $StartBat) }
    exit 0
}
if ((Test-Venv) -and $PackagesOk) {
    # Prints one line per requirement. Its exit code is not a failure here: some lines need you, not the installer.
    $ok = Run $VenvPy @('-m', 'web.system') $checkEnv
    if ($Pdflatex) {
        $ok = Run $VenvPy @('-m', 'web.system', '--pdf') $checkEnv
        if (-not $ok) { Fail 'LaTeX is installed but could not build a test PDF (the reason is just above, and in install.log)' }
    }
}
if ($script:Failed.Count -gt 0) {
    Say ''
    Say 'Some steps need another try:'
    foreach ($problem in $script:Failed) { Say ('   - {0}' -f $problem) }
    Say 'Running the installer again is safe: it only does what is still missing.'
    Say 'If it keeps failing, send the file install.log (in this folder) to whoever gave you the app.'
}
if ($Prefix) {
    Say ''
    Say ('Test install finished under {0}. To try the app''s tools against it, in PowerShell:' -f $Prefix)
    Say ('   $env:RESUME_AGENT_PREFIX = "{0}"; & "{1}" --help' -f $Prefix, $RaExe)
}
elseif ($PackagesOk -and -not $NoStart) {
    Say ''
    Say 'Starting Resume Agent. From now on, use the "Resume Agent" shortcut on your Desktop.'
    Say '(If the app was already open, close its window and start it again to use the update.)'
    Start-Process -FilePath $StartBat -WorkingDirectory $Root
}
if ($script:Failed.Count -gt 0) { exit 1 }
exit 0
