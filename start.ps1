Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host "  Starting ArmorRefund IQ Dashboard..." -ForegroundColor Green
Write-Host "=======================================================" -ForegroundColor Cyan

$pythonExe = "C:\Users\Sparsh\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if (Test-Path $pythonExe) {
    & $pythonExe run.py --port 8000
} else {
    python run.py --port 8000
}
