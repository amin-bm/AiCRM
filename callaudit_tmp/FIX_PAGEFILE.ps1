# FIX PAGEFILE — CallAudit
# پرجایل را از «ثابت ۲GB» به «مدیریت سیستمی» برمی‌گرداند.
# باید با دسترسی Admin اجرا شود (RUN_TEST.bat از طریق FIX_PAGEFILE.bat خودش ایمی‌ـنیت می‌کند).

Write-Host 'پرجایل فعلی:' -ForegroundColor Cyan
Get-CimInstance Win32_PageFileUsage | Format-List Name,AllocatedBaseSize,CurrentUsage

Write-Host 'تنظیم پرجایل روی حالت مدیریت سیستمی (System-managed)...' -ForegroundColor Cyan
try {
    Set-CimInstance -Query 'SELECT * FROM Win32_ComputerSystem' -Property @{AutomaticManagedPagefile=$true}
    Write-Host ''
    Write-Host 'انجام شد! برای اعمال، ویندوز را RESTART کنید.' -ForegroundColor Green
    Write-Host 'بعد از ری‌استارت، RUN_TEST.bat را برای تست کامل اجرا کنید.' -ForegroundColor Green
} catch {
    Write-Host 'خطا: دسترسی Admin لازم است!' -ForegroundColor Red
}
Read-Host 'برای بستن Enter بزنید'
