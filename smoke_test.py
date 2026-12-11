# -*- coding: utf-8 -*-
"""Smoke test روی دیتابیس واقعی (PostgreSQL) با django.test.Client."""
import os
import secrets

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from django.test import Client
from accounts.models import CompanyMember, UserProfile
from deals.models import Deal
from tasks.models import Task

c = Client()

# 1) anonymous redirect to login
r = c.get('/')
assert r.status_code == 302 and '/accounts/login/' in r['Location'], r.status_code
print('anonymous -> login redirect OK')

# 2) login
assert c.login(username='admin', password='admin12345')
print('login OK')

# 3) all GET pages
for url in ['/', '/contacts/', '/companies/', '/deals/', '/tasks/', '/contacts/?q=سارا', '/admin/']:
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code)
    print('GET', url, '-> 200')

# 3b) panel pages for superuser (بدون شرکت فعال = بدون محدودیت)
for url in ['/panel/', '/panel/team/', '/panel/board/', '/panel/tasks/', '/panel/scores/']:
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code)
    print('GET', url, '-> 200 (superuser)')

# 4) content sanity: Persian digits + jalali date on dashboard
r = c.get('/')
body = r.content.decode('utf-8')
assert '۱۴۰۵' in body, 'jalali year missing'
assert '۰' in body or '۱' in body
print('jalali/persian digits OK')

# 5) deal move API
deal = Deal.objects.first()
old_stage = deal.stage
r = c.post(f'/deals/{deal.pk}/move/', data='{"stage": "won", "index": 0}', content_type='application/json')
assert r.status_code == 200 and r.json()['ok'], (r.status_code, r.content)
deal.refresh_from_db()
assert deal.stage == 'won'
print('deal_move API OK')

# 6) bad stage rejected
r = c.post(f'/deals/{deal.pk}/move/', data='{"stage": "hack"}', content_type='application/json')
assert r.status_code == 400
print('bad stage rejected OK')

# 7) task toggle
task = Task.objects.filter(done=False).first()
r = c.post(f'/tasks/{task.pk}/toggle/')
assert r.status_code == 200 and r.json()['done'] is True
task.refresh_from_db()
assert task.done is True
print('task toggle OK')

# 8) create contact via POST
r = c.post('/contacts/create/', data={'first_name': 'تست', 'last_name': 'سمتی', 'email': 'x@y.com', 'phone': '123'}, follow=True)
assert r.status_code == 200
from contacts.models import Contact
assert Contact.objects.filter(first_name='تست').exists()
print('contact create OK')

# 9) CSRF protection present on POST without token
c2 = Client(enforce_csrf_checks=True)
c2.login(username='admin', password='admin12345')
r = c2.post('/contacts/create/', data={'first_name': 'هکر'})
assert r.status_code == 403
print('CSRF enforced OK')

# 10) registration: بدون شرکت → صفحهٔ انتظار + کد اختصاصی؛ مسدود از برنامه
c3 = Client()  # کلاینت تازه — کاربر admin لاگین نیست
uname = 'smoke' + secrets.token_hex(3)
r = c3.post('/accounts/register/', data={'username': uname, 'password1': 'Smoke1234!', 'password2': 'Smoke1234!'})
assert r.status_code == 302 and '/accounts/pending/' in r['Location'], (r.status_code, r.get('Location'))
r = c3.get('/')
assert r.status_code == 302 and '/accounts/pending/' in r['Location'], (r.status_code, r.get('Location'))
r = c3.get('/accounts/pending/')
assert r.status_code == 200
profile = UserProfile.objects.get(user__username=uname)
assert profile.join_code and len(profile.join_code) == 8
assert profile.formatted_code in r.content.decode('utf-8'), 'کد اختصاصی در صفحهٔ انتظار نیست'
assert not CompanyMember.objects.filter(user__username=uname).exists()
print('register -> pending + join code OK')
from django.contrib.auth.models import User
User.objects.filter(username=uname).delete()  # پاکسازی

print('\nALL SMOKE TESTS PASSED')
