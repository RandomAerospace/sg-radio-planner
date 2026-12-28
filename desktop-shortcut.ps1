# Puts "SG Radio Planner" on the desktop
$root = $PSScriptRoot
$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'SG Radio Planner.lnk'))
$s.TargetPath = "$root\.venv\Scripts\pythonw.exe"; $s.Arguments = "`"$root\desktop.pyw`""; $s.WorkingDirectory = $root
$s.IconLocation = "$root\app\planner.ico"; $s.Description = 'Radio planner for Singapore'; $s.Save()
