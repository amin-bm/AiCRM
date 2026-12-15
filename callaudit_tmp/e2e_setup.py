# -*- coding: utf-8 -*-
import sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from pathlib import Path
from django.contrib.auth import get_user_model
from companies.models import Company
from deals.models import Deal
from tasks.models import Task
from django.core.files import File
from callaudit.models import CallSession
from callaudit import services

User = get_user_model()
print('--- data ---')
for c in Company.objects.all()[:5]:
    print('company:', c.id, getattr(c, 'name', ''))
for u in User.objects.all()[:12]:
    print('user:', u.id, u.username, 'staff=', u.is_staff, 'super=', u.is_superuser)
for d in Deal.objects.all()[:5]:
    print('deal:', d.id, str(d)[:60], 'company=', getattr(d, 'company_id', None))
for t in Task.objects.all()[:5]:
    print('task:', t.id, str(t)[:60], 'deal=', getattr(t, 'deal_id', None))

company = Company.objects.first()
member = User.objects.filter(is_staff=False).order_by('id').first() or User.objects.first()
deal = Deal.objects.filter(company=company).first() if company else None
deal = deal or Deal.objects.first()
task = None
try:
    task = Task.objects.filter(deal=deal).first() if deal else None
except Exception:
    pass
task = task or Task.objects.first()

audio_path = Path('media/calls/01.mp3')
print('audio exists:', audio_path.exists(),
      audio_path.stat().st_size if audio_path.exists() else '')
assert audio_path.exists(), '01.mp3 found!'

call = CallSession.objects.create(
    tenant=company,
    member=member,
    deal=deal,
    task=task,
    title='تست سرتاسری — 01.mp3',
    audio=File(audio_path.open("rb"), name=audio_path.name),
    created_by=User.objects.filter(is_superuser=True).first() or User.objects.first(),
)
print('CREATED CallSession id=', call.id, 'status=', call.status)
services.refresh_snapshot(call)
import json as _json
print('context_snapshot:', _json.dumps(call.context_snapshot, ensure_ascii=False)[:300])
