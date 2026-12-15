# -*- coding: utf-8 -*-
"""تست سرتاسری تحلیل مکالمه — با استفاده از سرور دستیار Studio (بدون رم اضافه).

این اسکریپت چه می‌کند:
  ۱. پروسهٔ llama-server مربوط به Studio (که در خط فرمانش 'studio' هست) را پیدا
     می‌کند و پورت، نام مدل (alias) و فایل کلید API آن را استخراج می‌کند.
  ۲. از طریق متغیرهای محیطی به worker می‌دهد که همان سرور را استفاده کند و
     سرور داخلی خودش را بالا نیاورد (چون ~۳۳GB رم آزاد لازم دارد و کنار
     سرور Studio جا نمی‌شود).
  ۳. نشست‌های pending قدیمی را می‌بندد، یک نشست تست جدید از media/calls/01.mp3
     می‌سازد، worker.py --once را اجرا می‌کند و نتیجه را نشان می‌دهد.

روش اجرا (دابل‌کلیک روی RUN_TEST.bat یا در cmd):
  python callaudit_tmp\run_e2e.py             # تست کامل
  python callaudit_tmp\run_e2e.py --detect    # فقط تشخیص سرور Studio (بدون تحلیل)
  python callaudit_tmp\run_e2e.py --llm-only  # فقط تحلیل LLM (بدون Whisper — وقتی commit/RAM پر است)

نکته: حین اجرای تحلیل، پیام‌های جدید به دستیار ارسال نکنید چون سرور
(studio) فقط یک درخواست را همزمان پردازش می‌کند (--parallel 1).
"""
import os
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PROJECT = Path(__file__).resolve().parent.parent  # D:\AICRM\AiCRM
DETECT_ONLY = '--detect' in sys.argv
LLM_ONLY = '--llm-only' in sys.argv

PS_FIND = (
    "$p = Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" "
    "| Where-Object { $_.CommandLine -match 'studio|api-key-file' } "
    "| Select-Object -First 1; "
    "if ($p) { $cl = $p.CommandLine; "
    "$port = [regex]::Match($cl, '--port\\s+(\\d+)').Groups[1].Value; "
    "$alias = [regex]::Match($cl, '--alias\\s+(\\S+)').Groups[1].Value; "
    "$kf = [regex]::Match($cl, '--api-key-file\\s+(\\S+)').Groups[1].Value; "
    "Write-Output ($port + '|' + $alias + '|' + $kf) }"
)


def find_studio_server():
    """>>>(port, alias, key_file)<<< یا None اگر سرور Studio پیدا نشود."""
    try:
        out = subprocess.run(
            ['powershell', '-NoProfile', '-Command', PS_FIND],
            capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        print(f'[!] خطا در اجرای PowerShell: {exc}')
        return None
    line = ''
    for ln in reversed((out.stdout or '').strip().splitlines()):
        if '|' in ln:
            line = ln.strip()
            break
    if not line:
        return None
    parts = line.split('|', 2)
    if len(parts) < 3:
        return None
    return parts[0].strip(), parts[1].strip(), parts[2].strip()


def sh(code):
    """اجرای کد داخل Django shell پروژه (با cwd درست)."""
    return subprocess.run(
        [sys.executable, '-X', 'utf8', 'manage.py', 'shell', '-c', code],
        cwd=str(PROJECT)).returncode


def main():
    print('=' * 62)
    print('  تست سرتاسری تحلیل مکالمه — حالت لوکال (CallAudit)')
    print('=' * 62)

    info = find_studio_server()
    if not info:
        print('[!] پروسهٔ سرور Studio پیدا نشد (llama-server با studio در خط فرمان).')
        print('    دو راه حل:')
        print('    الف) اول Studio (دستیار) را بالا بیاورید و این اسکریپت را دوباره اجرا کنید؛')
        print('    ب) Studio را کامل ببندید (تا ~۳۵GB رم آزاد شود) و بعد اجرا کنید —')
        print('       در این حالت worker سرور Qwen4 خودش را روی پورت ۱۱۴۳۵ بالا می‌آورد.')
        return 1
    port, alias, keyfile = info
    print(f'[+] سرور Studio پیدا شد: پورت={port} | مدل={alias}')
    print(f'[+] فایل کلید: {keyfile}')

    if DETECT_ONLY:
        try:
            exists = Path(keyfile).exists() if keyfile else False
        except Exception:  # noqa: BLE001
            exists = '?'
        print(f'[+] وجود فایل کلید: {exists}')
        print('\n[حالت --detect] فقط تشخیص سرور انجام شد؛ کلید خوانده نشد و تحلیل اجرا نشد.')
        return 0

    key = ''
    try:
        if keyfile and Path(keyfile).exists():
            key = Path(keyfile).read_text(encoding='utf-8', errors='replace').strip()
    except Exception as exc:  # noqa: BLE001
        print(f'[!] خواندن فایل کلید ناموفق بود: {exc}')
    if not key:
        print('[!] کلید API خوانده نشد — درخواست تحلیل با خطای 401 رد می‌شود!')
        print('    مطمئن شوید Studio در حال اجراست و فایل کلید وجود دارد.')
    else:
        print(f'[+] کلید API خوانده شد ({len(key)} نویسه) — برای امنیت چاپ نمی‌شود.')

    os.environ['CALLAUDIT_LLM_URL'] = f'http://127.0.0.1:{port}'
    os.environ['CALLAUDIT_LLM_MODEL'] = alias or 'qwen4-local'
    if key:
        os.environ['CALLAUDIT_LLM_API_KEY'] = key
    os.environ.setdefault('CALLAUDIT_WHISPER_DEVICE', 'cpu')
    print(f'[+] هدف تحلیل: {os.environ["CALLAUDIT_LLM_URL"]} (مدل={os.environ["CALLAUDIT_LLM_MODEL"]})')
    print('[+] Whisper روی CPU — چون VRAM تقریباً پر است.')

    if LLM_ONLY:
        print('\n[حالت --llm-only] از پیاده‌سازی صوت (Whisper) می‌پریم.')
        print('فقط مسیر تحلیل LLM با متن نمونهٔ زیر سنجیده می‌شود:')
        print('callaudit_tmp/sample_transcript.txt')
        return sh("exec(open('callaudit_tmp/llm_only_test.py', encoding='utf-8').read())")

    print('\n[1/3] بستن نشست‌های pending قدیمی…')
    sh("from callaudit.models import CallSession; "
       "n = CallSession.objects.filter(status='pending').update(status='done'); "
       "print('session‌های بسته‌شده:', n)")

    print('[2/3] ساخت نشست تست جدید از media/calls/01.mp3…')
    rc = sh("exec(open('callaudit_tmp/e2e_setup.py', encoding='utf-8').read())")
    if rc != 0:
        print('[!] e2e_setup ناموفق بود — خروجی بالا را ببینید.')
        return rc

    print('\n[3/3] اجرای worker (پیاده‌سازی صوت + تحلیل LLM)…')
    print("      ممکن است ۳ تا ۱۰ دقیقه طول بکشد. لطفاً حین آن به دستیار پیام ندهید.")
    rc = subprocess.run(
        [sys.executable, '-X', 'utf8', str(PROJECT / 'callaudit' / 'worker.py'), '--once'],
        cwd=str(PROJECT)).returncode
    if rc != 0:
        print(f'\n[!] worker با کد {rc} خارج شد — لاگ بالا را ببینید.')

    print('\n' + '=' * 62)
    print('  نتیجهٔ نهایی')
    print('=' * 62)
    sh("from callaudit.models import CallSession; "
       "s = CallSession.objects.order_by('-id').first(); "
       "print('شناسه نشست:', s.id, '| وضعیت:', s.status); "
       "print(' verdict:', getattr(s, 'verdict', '') or '(خالی)'); "
       "print('--- متن پیاده‌شده (۴۰۰ نویسه اول) ---'); print((s.transcript or '')[:400]); "
       "print('--- گزارش تحلیل (۱۲۰۰ نویسه اول) ---'); print((s.analysis or '')[:1200]); "
       "print('--- داده‌های ساخت‌یافته ---'); print(s.analysis_data); "
       "print('--- خطا ---'); print(getattr(s, 'error_message', '') or '(ندارد)')")
    return rc


if __name__ == '__main__':
    sys.exit(main())
