# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, r'D:\AICRM\AiCRM')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django; django.setup()
from callaudit.models import CallSession
from callaudit.worker import Diarizer, format_transcript

segs = [dict(s) for s in CallSession.objects.get(id=7).segments]
d = Diarizer()
print('backend =', d.backend)
segs, info = d.label(segs, r'D:\AICRM\AiCRM\media\calls\01_aWwDe8h.mp3')
print('info =', info)
for s in segs:
    print(f"  [{s['speaker']}] {s['text'][:45]}")
