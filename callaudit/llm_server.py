# -*- coding: utf-8 -*-
"""اطمینان از اجرای سرور لوکال Qwen4 (llama-server) — بدون وابستگی به جنگو.

هم توسط worker.py (خارج از جنگو) و هم توسط services.py (داخل جنگو) استفاده می‌شود.
اگر سرور بالا نباشد، با فایل‌های GGUF موجود در D:\ollama\models آن را اجرا می‌کند.
"""
import json
import os
import subprocess
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_DIR = HERE.parent
MODELS_DIR = Path(os.environ.get('CALLAUDIT_MODELS_DIR', r'D:\ollama\models'))
LLM_URL = os.environ.get('CALLAUDIT_LLM_URL', 'http://127.0.0.1:11435')
LLM_SERVER_EXE = Path(os.environ.get(
    'CALLAUDIT_LLM_SERVER_EXE', r'D:\AI\llama.cpp\llama-server.exe'))
# لایه‌های روی GPU: پیش‌فرض ۰ (CPU) چون GPU معمولاً در استفادهٔ دیگری است
# (سرور مدل دستیار). در صورت آزادبودن VRAM می‌توان با متغیر محیطی
# CALLAUDIT_LLM_NGL مقدار بالاتری داد (مثلاً 12 برای RTX 3060).
LLM_NGL = os.environ.get('CALLAUDIT_LLM_NGL', '0')
LLM_CTX = os.environ.get('CALLAUDIT_LLM_CTX', '8192')   # پنجرهٔ متن
LLM_ALIAS = os.environ.get('CALLAUDIT_LLM_MODEL', 'qwen4-local')
CREATE_NO_WINDOW = 0x08000000


def find_model_shard1():
    """اولین shard مدل Qwen4 را از پوشهٔ مدل‌ها پیدا می‌کند."""
    candidates = sorted(MODELS_DIR.glob('Qwen4*00001-of-*.gguf'))
    if candidates:
        return str(candidates[0])
    candidates = sorted(MODELS_DIR.glob('*00001-of-*.gguf'))
    return str(candidates[0]) if candidates else ''


def server_up(url=None, timeout=2):
    url = url or LLM_URL
    try:
        with urllib.request.urlopen(f'{url}/health', timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def server_info(url=None):
    """اطلاعات سبک از /v1/models (برای نمایش در پنل)."""
    url = url or LLM_URL
    try:
        with urllib.request.urlopen(f'{url}/v1/models', timeout=3) as r:
            data = json.loads(r.read().decode('utf-8'))
        models = [m.get('id') for m in data.get('data', [])]
        return {'up': True, 'models': models}
    except Exception:
        return {'up': False, 'models': []}


def start_server(url=None, wait=300, ngl=None, ctx=None, retries=2):
    """اجرای llama-server (پس‌زمینه) و صبر برای آماده‌شدن. (bool, msg) برمی‌گرداند.

    در صورت کرش یا دیربالاآمدن سرور، حداکثر retries بار دیگر تلاش می‌کند
    (کرش گهگاهِ GGML_ASSERT هنگام بارگذاری این مدل روی CPU دیده شده است).
    """
    url = url or LLM_URL
    if server_up(url):
        return True, 'سرور مدل از قبل در حال اجرا بود.'
    if not LLM_SERVER_EXE.is_file():
        return False, f'llama-server.exe پیدا نشد: {LLM_SERVER_EXE}'
    shard1 = find_model_shard1()
    if not shard1:
        return False, f'فایل GGUF مدل در {MODELS_DIR} پیدا نشد.'
    port = url.rsplit(':', 1)[-1]
    args = [
        str(LLM_SERVER_EXE), '-m', shard1,
        '--host', '127.0.0.1', '--port', port,
        '-c', str(ctx or LLM_CTX), '-ngl', str(ngl or LLM_NGL),
        # لَزی‌مود off: بدون آن، خواندن جدول n-gram از دیسک روی CPU با
        # GGML_ASSERT(ctx->mem_buffer != NULL) کرش می‌کند (تست‌شده با b13171).
        # با off، جدول (~۱۴GB) در رم بارگذاری می‌شود — سیستم ۶۴GB رم دارد.
        '-lzm', 'off',
        '--alias', LLM_ALIAS, '--jinja',
    ]
    log_dir = HERE / 'logs'
    log_dir.mkdir(exist_ok=True)
    last_err = 'سرور آماده نشد.'
    for attempt in range(1, retries + 2):
        with open(log_dir / 'llama_server.log', 'a', encoding='utf-8') as log:
            log.write(f'\n===== تلاش {attempt} — {datetime.now():%Y-%m-%d %H:%M:%S} =====\n'
                      + ' '.join(args) + '\n')
            proc = subprocess.Popen(
                args, cwd=str(LLM_SERVER_EXE.parent),
                stdout=log, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        deadline = time.time() + wait
        while time.time() < deadline:
            time.sleep(2)
            if server_up(url, timeout=3):
                return True, 'سرور مدل محلی (llama-server) اجرا شد.'
            if proc.poll() is not None:
                last_err = (f'سرور در تلاش {attempt} با کد خروج {proc.returncode} '
                            f'خارج شد (احتمالاً کرش بارگذاری).')
                break
        else:
            last_err = f'سرور در تلاش {attempt} تا {wait} ثانیه پاسخ نداد.'
    return False, last_err + ' (لاگ: callaudit/logs/llama_server.log).'


if __name__ == '__main__':
    ok, msg = start_server()
    print(('OK: ' if ok else 'FAIL: ') + msg)
    raise SystemExit(0 if ok else 1)
