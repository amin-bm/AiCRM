# -*- coding: utf-8 -*-
"""سرویس‌های جنگو برای ماژول تحلیل مکالمات:
ثبت وضعیت کارتابل/وظیفه، مدیریت worker لوکال و سرور مدل Qwen4.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

BASE_DIR = Path(settings.BASE_DIR)
WORKER_SCRIPT = BASE_DIR / 'callaudit' / 'worker.py'
STATUS_FILE = BASE_DIR / 'callaudit' / 'worker_status.json'
LOG_DIR = BASE_DIR / 'callaudit' / 'logs'
CREATE_NO_WINDOW = 0x08000000
WORKER_ALIVE_SECONDS = 120


# ----------------------------- وضعیت کارتابل/وظیفه -----------------------------
def _iso(dt):
    return dt.isoformat() if dt else ''


def build_context_snapshot(call):
    """متن کارتابل/وظیفه/نظرات را در همان لحظهٔ صف‌شدن منجمد می‌کند."""
    snap = {'taken_at': timezone.now().isoformat()}
    if call.member:
        snap['member'] = {
            'name': call.member.get_full_name() or call.member.username,
        }
    if call.deal:
        d = call.deal
        snap['deal'] = {
            'title': d.title,
            'stage': d.get_stage_display() if hasattr(d, 'get_stage_display') else str(d.stage),
            'value': d.value,
            'notes': d.notes or '',
            'contact': getattr(d.contact, 'name', '') or '',
            'company': getattr(getattr(d.contact, 'company', None), 'name', '') or '',
            'expected_close': _iso(d.expected_close),
        }
    if call.task:
        t = call.task
        snap['task'] = {
            'title': t.title,
            'done': bool(t.done),
            'priority': t.get_priority_display() if hasattr(t, 'get_priority_display') else str(t.priority),
            'due_date': _iso(t.due_date),
            'comments': [
                {'author': c.author.get_full_name() or c.author.username, 'body': c.body}
                for c in t.comments.order_by('-created_at')[:5]
            ],
        }
    return snap


def refresh_snapshot(call):
    call.context_snapshot = build_context_snapshot(call)
    call.save(update_fields=['context_snapshot', 'updated_at'])
    return call.context_snapshot


# ----------------------------- worker لوکال -----------------------------
def worker_python():
    """پایتونی که مدل‌های لوکال رویش نصب است (سراسری)، با fallback."""
    p = Path(getattr(settings, 'CALLAUDIT_WORKER_PYTHON', ''))
    if p.is_file():
        return str(p)
    return sys.executable


def worker_status():
    """وضعیت فایل worker_status.json + تشخیص زنده‌بودن (beat تازه)."""
    try:
        data = json.loads(STATUS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'alive': False}
    beat = data.get('last_beat')
    alive = False
    if beat:
        try:
            beat_dt = datetime.fromisoformat(beat)
            if timezone.is_naive(beat_dt):
                beat_dt = timezone.make_aware(beat_dt)
            alive = timezone.now() - beat_dt < timedelta(seconds=WORKER_ALIVE_SECONDS)
        except ValueError:
            pass
    data['alive'] = alive
    return data


def spawn_worker():
    """اجرای worker در پس‌زمینه. (bool, msg) برمی‌گرداند."""
    st = worker_status()
    if st.get('alive'):
        return False, 'AI Worker از قبل در حال اجراست.'
    if not WORKER_SCRIPT.is_file():
        return False, f'اسکریپت worker پیدا نشد: {WORKER_SCRIPT}'
    LOG_DIR.mkdir(exist_ok=True)
    log = open(LOG_DIR / 'worker.log', 'a', encoding='utf-8')
    py = worker_python()
    # تنظیمات دیتابیس و مدل‌ها را صریح به worker می‌دهیم تا از settings جنگو
    # همان منبع حقیقت بماند (worker خارج از جنگو اجرا می‌شود).
    db = settings.DATABASES.get('default', {})
    env = dict(os.environ)
    env.update({
        'DB_NAME': str(db.get('NAME', '')),
        'DB_USER': str(db.get('USER', '')),
        'DB_PASSWORD': str(db.get('PASSWORD', '')),
        'DB_HOST': str(db.get('HOST', '127.0.0.1') or '127.0.0.1'),
        'DB_PORT': str(db.get('PORT', '5432') or '5432'),
    })
    for key in ('CALLAUDIT_LLM_URL', 'CALLAUDIT_LLM_MODEL', 'CALLAUDIT_LLM_NGL',
                'CALLAUDIT_LLM_CTX', 'CALLAUDIT_MODELS_DIR', 'CALLAUDIT_WHISPER_DIR',
                'CALLAUDIT_ECAPA_DIR', 'CALLAUDIT_PYANNOTE_DIR', 'CALLAUDIT_MEDIA_ROOT'):
        val = getattr(settings, key, None)
        if val:
            env[key] = str(val)
    try:
        subprocess.Popen(
            [py, str(WORKER_SCRIPT), '--interval', '5'],
            cwd=str(BASE_DIR), stdout=log, stderr=subprocess.STDOUT,
            env=env, creationflags=CREATE_NO_WINDOW,
        )
    except OSError as e:
        return False, f'اجرای worker ناموفق بود: {e}'
    time.sleep(1.5)
    if worker_status().get('alive'):
        return True, 'AI Worker اجرا شد؛ صف تحلیل پردازش می‌شود.'
    return True, 'AI Worker اجرا شد (لاگ: callaudit/logs/worker.log).'


def ensure_llm_server():
    """سرور مدل Qwen4 (llama-server) را در صورت نیاز بالا می‌آورد."""
    from callaudit import llm_server
    ok, msg = llm_server.start_server(
        url=getattr(settings, 'CALLAUDIT_LLM_URL', llm_server.LLM_URL),
    )
    return ok, msg
