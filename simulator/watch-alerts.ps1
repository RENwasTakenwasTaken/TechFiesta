# Live console for the vitals demo: shows only the demo's lines from ThingsBoard's log.
# Read-only. Close the window or press Ctrl+C to stop watching (the simulator keeps running).
param([string]$Log = "C:\Users\aryan\Downloads\thingsboard-windows-4.3.1.9\thingsboard\logs\thingsboard.log", [int]$History = 0)
$Host.UI.RawUI.WindowTitle = "Vitals alerts"
Write-Host "Watching for alerts. 1 second = 1 simulated minute. Each condition starts after 30 quiet seconds.`n" -ForegroundColor Gray
Get-Content -LiteralPath $Log -Wait -Tail $History -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\S+ (\d\d:\d\d:\d\d),\d+ .*? VITALS \| (.*)$') {
        $time = $Matches[1]; $text = $Matches[2]
        $color = 'Gray'
        if ($text -like '-------*') { Write-Host ""; $color = 'Cyan' }
        elseif ($text -like 'ALERT*false alarm*') { $color = 'Magenta' }
        elseif ($text -like 'ALERT*MAJOR*' -or $text -like 'ALERT*CRITICAL*') { $color = 'Red' }
        elseif ($text -like 'ALERT*') { $color = 'Yellow' }
        elseif ($text -like 'cleared*') { $color = 'DarkGreen' }
        elseif ($text -like 'FAILURE*') { $color = 'White' }
        Write-Host "$time  $text" -ForegroundColor $color
    }
}
