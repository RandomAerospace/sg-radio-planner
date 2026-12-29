<# Builds the documentation, the installer and the map download into dist\.
   Needs uv, Doxygen 1.18, Inno Setup 6.7 and a finished map: app\data and data\rt under -Map (default: this folder).
     powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Map D:\map] [-Doxygen path] [-Iscc path] #>
param([string]$Map, [string]$Doxygen = 'doxygen', [string]$Iscc = 'ISCC', [string]$Version = '1.1.0')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot; if (-not $Map) { $Map = $root }
$app = "$root\build\app"; $py = "$app\python"; $pythonVersion = '3.12.16'
function Invoke-Checked([string]$what, [scriptblock]$run) { & $run; if ($LASTEXITCODE) { throw "$what failed with code $LASTEXITCODE" } }

if (Test-Path "$root\build\app") { Remove-Item -Recurse -Force "$root\build\app" }
New-Item -ItemType Directory -Force $app, "$root\build\docs", "$root\dist" | Out-Null

# Python with only what the server, the ray tracer and the window need. The map builder's packages stay out
Push-Location $root
try {
  Invoke-Checked 'uv python' { uv python install -q $pythonVersion }
  $pythonPath = uv python find --managed-python --no-project $pythonVersion
  if ($LASTEXITCODE -or -not $pythonPath) { throw "Managed Python $pythonVersion not found" }
  $home312 = Split-Path $pythonPath
  Copy-Item -Recurse $home312 $py
  Invoke-Checked 'uv export' { uv export --frozen --no-dev --prune rasterio --prune shapely --prune pyproj -q -o build\locked.txt }
  Invoke-Checked 'uv pip' { uv pip install -q --python "$py\python.exe" --break-system-packages --link-mode copy --require-hashes -r build\locked.txt }
  foreach ($x in 'tcl', 'include', 'libs', 'share', 'Scripts', 'BUILD', 'etc', 'Lib\idlelib', 'Lib\tkinter', 'Lib\turtledemo', 'Lib\test', 'Lib\ensurepip', 'Lib\EXTERNALLY-MANAGED', 'DLLs\_tkinter.pyd', 'DLLs\tcl*.dll', 'DLLs\tk*.dll', 'Lib\site-packages\pip*') {
    if (Test-Path "$py\$x") { Remove-Item -Recurse -Force "$py\$x" } }
  Get-ChildItem "$py\Lib\site-packages\sionna\rt\scenes" -Directory | Remove-Item -Recurse -Force
  Get-ChildItem $py -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
  Invoke-Checked 'import check' { & "$py\python.exe" -B -c "import sionna.rt, webview, requests, numpy" }

  $inventory = uv pip list -q --python "$py\python.exe" --format freeze
  if ($LASTEXITCODE -or -not $inventory) { throw "Could not inventory staged dependencies" }
  Set-Content -LiteralPath "$app\runtime-requirements.txt" -Encoding ascii -Value (@("# CPython $pythonVersion") + $inventory)

  # Doxygen leaves obsolete pages behind when source files change.
  if (Test-Path -LiteralPath "$root\build\docs\html") {
    Remove-Item -LiteralPath "$root\build\docs\html" -Recurse -Force
  }
  Invoke-Checked 'Doxygen' { & $Doxygen Doxyfile }
  Invoke-Checked 'documentation check' { & "$py\python.exe" -B "$PSScriptRoot\check_docs.py" "$root\build\docs\html" }
} finally { Pop-Location }

# The app, its map and its papers
Copy-Item "$root\server.py", "$root\raytrace.py", "$root\desktop.pyw", "$root\LICENSE", "$root\NOTICE.txt", "$root\THIRD_PARTY.md", "$root\README.md", "$root\CHANGELOG.md" $app
New-Item -ItemType Directory -Force "$app\pipeline", "$app\app" | Out-Null
Copy-Item "$root\pipeline\regions.json" "$app\pipeline"
foreach ($x in 'index.html', 'style.css', 'planner.ico', 'js', 'media', 'vendor') { Copy-Item -Recurse "$root\app\$x" "$app\app\$x" }
Copy-Item -Recurse "$root\licenses" "$app\licenses"
Copy-Item -Recurse "$root\gnuradio" "$app\gnuradio" -Exclude '.env', '__pycache__'
New-Item -ItemType Directory -Force "$app\data\phy" | Out-Null; Copy-Item "$root\data\phy\tables.json", "$root\data\phy\sources.md" "$app\data\phy"
Copy-Item -Recurse "$root\build\docs\html" "$app\documentation"
Invoke-Checked 'map staging' { & "$py\python.exe" -B "$PSScriptRoot\map_files.py" "$Map" "$app" }
Invoke-Checked 'Inno Setup' { & $Iscc /Q "/DVersion=$Version" "$PSScriptRoot\installer.iss" }

# Downloads besides the installer: the map for source users (with footprints, as the ODbL asks) and the documentation
Invoke-Checked 'zip' { & "$py\python.exe" -B "$PSScriptRoot\zips.py" $root $Map $Version }
$sums = Get-ChildItem "$root\dist" -File -Filter "*-$Version.*" | ForEach-Object { "$((Get-FileHash $_.FullName).Hash.ToLower())  $($_.Name)`n" }
[IO.File]::WriteAllText("$root\dist\SHA256SUMS.txt", -join $sums)  # LF only: sha256sum -c rejects CRLF
Get-Content "$root\dist\SHA256SUMS.txt"
