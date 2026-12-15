# -*- coding: utf-8 -*-
"""تست تحلیل LLM فقط (بدون Whisper) — برای وقتی که commit/RAM پر است.

داخل `manage.py shell` اجرا می‌شود (bzubeٔ run_e2e.py --llm-only).
context را از deal/task/member همان جدیدترین CallSession می‌سازد،
متن نمونه را به‌جای رونوشت صوتی استفاده می‌کند، worker.analyze_with_llm را
صدا می‌کند و نتیجه را در همان نشست ذخیره می‌کند تا در پنل مدیر دیده شود.
"""
import json
import sys
import time

sys.path.insert(0, 'callaudit')
import worker  # noqa: E402
from callaudit.models import CallSession  # noqa: E402

s = CallSession.objects.order_by('-id').first()
if s is None:
    raise SystemExit('نشستی پیدا نشد — اول تست کامل را یک بار اجرا کنید.')

transcript = open('callaudit_tmp/sample_transcript.txt', encoding='utf-8').read().strip()


def _s(obj, *names):
    """>>>first non-empty str field<<< (defensive against model fields)."""
    for n in names:
        v = getattr(obj, n, None)
        if callable(v):
            continue
        if v not in (None, ''):
            return str(v)
    return ''


deal, task, member = s.deal, s.task, s.member
contact = getattr(deal, 'contact', None) if deal is not None else None
comments = []
if task is not None and hasattr(task, 'comments'):
    try:
        comments = [{'author': _s(c.author, 'username'), 'body': c.body}
                    for c in task.comments.all()[:5]]
    except Exception:  # noqa: BLE001
        comments = []

ctx = {
    'deal': None if deal is None else {
        'title': _s(deal, 'title'),
        'stage': _s(deal, 'stage'),
        'value': _s(deal, 'value'),
        'contact': _s(contact, 'name', 'full_name') or (str(contact) if contact else ''),
        'expected_close': _s(deal, 'expected_close'),
        'notes': _s(deal, 'notes'),
    },
    'task': None if task is None else {
        'title': _s(task, 'title'),
        'done': bool(getattr(task, 'done', False)),
        'due_date': _s(task, 'due_date'),
        'priority': _s(task, 'priority'),
        'comments': comments,
    },
    'member': {
        'name': ((member.get_full_name()
                  if member is not None and hasattr(member, 'get_full_name') else '')
                 or (member.username if member is not None else '')),
    },
}
meta = 'مدت مکالمه: ۰۰:۰۱:۳۰ ساعت؛ زبان: fa — متن نمونه (تست مسیر LLM بدون Whisper)'

print('=' * 62)
print(f'نشست #{s.id} | deal={ctx["deal"]["title"] if ctx["deal"] else "-"} | '
      f'task={ctx["task"]["title"] if ctx["task"] else "-"}')
print(f'طول متن نمونه: {len(transcript)} نویسه')
print(f'هدف LLM: {worker.LLM_URL} | مدل={worker.LLM_MODEL} | '
      f'کلید={"تنظیم شده" if worker.LLM_API_KEY else "تنظیم نشده!!"}')
print('=' * 62)

t0 = time.time()
data, raw, seconds = worker.analyze_with_llm(ctx, transcript, meta)
print(f'\n[OK] تحلیل در {seconds} ثانیه انجام شد')
verdict = worker.normalize_verdict(data.get('verdict'))
print(f'verdict: {verdict}')
print('\n--- JSON ساخت‌یافته ---')
print(json.dumps(data, ensure_ascii=False, indent=2)[:2500])

report = worker.render_report(data, raw)
s.transcript = transcript
s.analysis = report
s.analysis_data = data
s.verdict = verdict
s.status = 'done'
s.error_message = ''
s.save()
print(f'\n[OK] در نشست #{s.id} ذخیره شد (status=done) — نتیجه در پنل مدیر قابل مشاهده است.')
