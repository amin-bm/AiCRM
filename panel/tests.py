# -*- coding: utf-8 -*-
"""سناریوی کامل چندکاربره: ثبت‌نام، افزودن با کد اختصاصی، تیم، امتیاز،
وظایف، تفکیک تنانت و سوییچ شرکت."""
import os
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CODE_ALPHABET, CODE_LENGTH, CompanyMember, Role, Status
from callaudit.models import CallSession
from companies.models import Company
from deals.models import Deal, DealScore
from tasks.models import Task

PASSWORD = 'Sup3r-Secret!2026'


def register(client, username, **extra):
    """ثبت‌نام ساده (بدون شرکت/نقش) → ریدایرکت به صفحهٔ انتظار.

    ویوی ثبت‌نام کاربر را لاگین می‌کند؛ برای ثبت‌نام بعدی باید خارج شد.
    """
    client.logout()
    return client.post(reverse('register'), {
        'username': username,
        'first_name': extra.get('first_name', ''),
        'last_name': extra.get('last_name', ''),
        'email': extra.get('email', ''),
        'phone': extra.get('phone', ''),
        'password1': PASSWORD,
        'password2': PASSWORD,
    })


def add_member(user, company, role=Role.EMPLOYEE, status=Status.ACTIVE, approved_by=None):
    return CompanyMember.objects.create(
        user=user, company=company, role=role, status=status, approved_by=approved_by,
        approved_at=timezone.now() if status == Status.ACTIVE else None,
    )


class MembershipWorkflowTests(TestCase):
    """چرخهٔ عضویت: ثبت‌نام ← کد ← مدیر اضافه می‌کند ← تیم/بلاک/کد تازه."""

    def setUp(self):
        self.company_a = Company.objects.create(name='داده‌پرداز آرش')
        self.company_b = Company.objects.create(name='گروه صنعتی نور')
        self.manager_a = User.objects.create_user('boss.a', password=PASSWORD)
        self.mem_manager_a = add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        self.company_a.owner = self.manager_a
        self.company_a.save(update_fields=['owner'])

    # ---------------------------------------------------- ثبت‌نام و کد

    def test_register_gets_unique_code_and_lands_on_pending(self):
        register(self.client, 'sara')
        profile = User.objects.get(username='sara').profile
        self.assertIsNotNone(profile.join_code)
        self.assertEqual(len(profile.join_code), CODE_LENGTH)
        self.assertTrue(set(profile.join_code) <= set(CODE_ALPHABET))

    def test_manager_adds_employee_with_code(self):
        register(self.client, 'sara')
        sara = User.objects.get(username='sara')
        self.client.force_login(self.manager_a)
        resp = self.client.post(reverse('panel:add'),
                                {'code': sara.profile.join_code, 'role': 'employee'}, follow=True)
        self.assertEqual(resp.status_code, 200)
        membership = CompanyMember.objects.get(user=sara, company=self.company_a)
        self.assertEqual(membership.status, Status.ACTIVE)
        self.assertEqual(membership.role, Role.EMPLOYEE)
        self.assertEqual(membership.approved_by, self.manager_a)
        # حالا کارمند داخل برنامه راه دارد
        self.client.force_login(sara)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)

    def test_code_with_spaces_and_dashes_accepted(self):
        register(self.client, 'ali')
        ali = User.objects.get(username='ali')
        pretty = f'{ali.profile.join_code[:4]}-{ali.profile.join_code[4:]}'
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:add'), {'code': pretty, 'role': 'employee'})
        self.assertTrue(CompanyMember.objects.filter(user=ali, company=self.company_a).exists())

    def test_wrong_code_rejected(self):
        self.client.force_login(self.manager_a)
        resp = self.client.post(reverse('panel:add'), {'code': 'ZZZZZZZZ', 'role': 'employee'}, follow=True)
        msgs = [m.message for m in resp.context['messages']]
        self.assertTrue(any('پیدا نشد' in m for m in msgs), msgs)

    def test_duplicate_add_is_idempotent(self):
        register(self.client, 'twice')
        twice = User.objects.get(username='twice')
        add_member(twice, self.company_a)
        self.client.force_login(self.manager_a)
        resp = self.client.post(reverse('panel:add'),
                                {'code': twice.profile.join_code, 'role': 'employee'}, follow=True)
        msgs = [m.message for m in resp.context['messages']]
        self.assertTrue(any('قبلاً' in m for m in msgs), msgs)
        self.assertEqual(CompanyMember.objects.filter(user=twice,
                                                       company=self.company_a).count(), 1)

    def test_superuser_code_cannot_be_added(self):
        root = User.objects.create_user('root', password=PASSWORD, is_superuser=True)
        root.profile.join_code = 'ROOT0001'
        root.profile.save(update_fields=['join_code'])
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:add'), {'code': 'ROOT0001', 'role': 'employee'}, follow=True)
        self.assertFalse(CompanyMember.objects.filter(user=root).exists())

    def test_regen_code_invalidates_old(self):
        register(self.client, 'regen')
        emp = User.objects.get(username='regen')
        member = add_member(emp, self.company_a)
        old_code = emp.profile.join_code
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:code', args=[member.pk]), follow=True)
        emp.profile.refresh_from_db()
        self.assertNotEqual(emp.profile.join_code, old_code)
        # کد قبلی دیگر کار نمی‌کند
        self.client.post(reverse('panel:add'), {'code': old_code, 'role': 'employee'}, follow=True)
        self.assertEqual(CompanyMember.objects.filter(user=emp,
                                                       company=self.company_a).count(), 1)

    # ---------------------------------------------------- صفحهٔ تیم

    def test_team_page_scoped_to_active_company(self):
        register(self.client, 'emp.a1')
        add_member(User.objects.get(username='emp.a1'), self.company_a)
        register(self.client, 'emp.b1')
        add_member(User.objects.get(username='emp.b1'), self.company_b)
        self.client.force_login(self.manager_a)
        resp = self.client.get(reverse('panel:team'))
        usernames = {m.user.username for m in resp.context['profiles']}
        self.assertIn('emp.a1', usernames)
        self.assertIn('boss.a', usernames)
        self.assertNotIn('emp.b1', usernames)  # عضو شرکت دیگر دیده نمی‌شود

    def test_block_and_unblock_member(self):
        register(self.client, 'blocked1')
        emp = User.objects.get(username='blocked1')
        member = add_member(emp, self.company_a)
        self.client.force_login(self.manager_a)
        url = reverse('panel:status', args=[member.pk])
        self.client.post(url)  # active → blocked
        member.refresh_from_db()
        self.assertEqual(member.status, Status.BLOCKED)
        # کارمند دسترسی‌اش را از دست می‌دهد
        self.client.force_login(emp)
        self.assertRedirects(self.client.get(reverse('dashboard')),
                             reverse('pending'), target_status_code=200)
        # مدیر دوباره فعالش می‌کند
        self.client.force_login(self.manager_a)
        self.client.post(url)
        member.refresh_from_db()
        self.assertEqual(member.status, Status.ACTIVE)

    def test_manager_cannot_block_self(self):
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:status', args=[self.mem_manager_a.pk]), follow=True)
        self.mem_manager_a.refresh_from_db()
        self.assertEqual(self.mem_manager_a.status, Status.ACTIVE)

    def test_employee_cannot_open_panel(self):
        register(self.client, 'plain')
        emp = User.objects.get(username='plain')
        add_member(emp, self.company_a)
        self.client.force_login(emp)
        for url in ('panel:dashboard', 'panel:team', 'panel:board',
                    'panel:tasks', 'panel:scores'):
            resp = self.client.get(reverse(url))
            self.assertRedirects(resp, reverse('dashboard'),
                                 target_status_code=200, msg_prefix=url)

    def test_superuser_team_add_requires_company_context(self):
        # سوپرکاربر شرکت فعالی ندارد؛ افزودن عضو باید پیام راهنما بدهد نه خطا
        register(self.client, 'orphan')
        orphan = User.objects.get(username='orphan')
        root = User.objects.create_user('root', password=PASSWORD, is_superuser=True)
        self.client.force_login(root)
        resp = self.client.post(reverse('panel:add'),
                                {'code': orphan.profile.join_code, 'role': 'employee'}, follow=True)
        msgs = [m.message for m in resp.context['messages']]
        self.assertTrue(any('بستر یک شرکت' in m for m in msgs), msgs)
        self.assertFalse(CompanyMember.objects.filter(user=orphan).exists())


class TenantIsolationTests(TestCase):
    """تنانت = شرکت مالک داده + سوییچ شرکت در هدر."""

    def setUp(self):
        self.company_a = Company.objects.create(name='شرکت آ')
        self.company_b = Company.objects.create(name='شرکت ب')
        self.manager_a = User.objects.create_user('boss.a', password=PASSWORD)
        add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        add_member(self.manager_a, self.company_b, role=Role.MANAGER)  # مدیر هر دو!
        self.emp_a = User.objects.create_user('emp.a', password=PASSWORD)
        add_member(self.emp_a, self.company_a)
        self.deal_a = Deal.objects.create(title='کارتابل آ', tenant=self.company_a,
                                          owner=self.emp_a, value=100)
        self.deal_b = Deal.objects.create(title='کارتابل ب', tenant=self.company_b, value=200)
        self.task_a = Task.objects.create(title='وظیفه آ', tenant=self.company_a,
                                          assignee=self.emp_a)
        self.task_b = Task.objects.create(title='وظیفه ب', tenant=self.company_b)

    def test_switcher_lists_memberships(self):
        self.client.force_login(self.manager_a)
        resp = self.client.get(reverse('panel:dashboard'))
        self.assertEqual(len(resp.context['company_memberships']), 2)
        # پیش‌فرض: الف (اول ترتیب نام، چون مدیر هر دو است)
        self.assertEqual(resp.wsgi_request.active_company, self.company_a)

    def test_switch_changes_scoped_data(self):
        self.client.force_login(self.manager_a)
        body = self.client.get(reverse('panel:board')).content.decode('utf-8')
        self.assertIn('کارتابل آ', body)
        self.assertNotIn('کارتابل ب', body)
        # سوییچ به ب
        self.client.post(reverse('switch_company', args=[self.company_b.pk]))
        self.assertEqual(self.client.session['active_company_id'], self.company_b.pk)
        body = self.client.get(reverse('panel:board')).content.decode('utf-8')
        self.assertIn('کارتابل ب', body)
        self.assertNotIn('کارتابل آ', body)

    def test_created_deal_gets_active_company_as_tenant(self):
        self.client.force_login(self.manager_a)
        self.client.post(reverse('deals:create'), {
            'title': 'کارتابل جدید', 'company': '', 'contact': '', 'value': 10,
            'stage': 'lead', 'expected_close': '', 'notes': '',
        })
        deal = Deal.objects.get(title='کارتابل جدید')
        self.assertEqual(deal.tenant, self.company_a)

    def test_cross_tenant_deal_is_404(self):
        self.client.force_login(self.manager_a)
        # دسترسی مستقیم به کارتابل شرکت ب در بستر شرکت آ → 404
        resp = self.client.get(reverse('deals:update', args=[self.deal_b.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_multi_company_employee_sees_per_company(self):
        emp_both = User.objects.create_user('emp.both', password=PASSWORD)
        add_member(emp_both, self.company_a)
        add_member(emp_both, self.company_b)
        deal_a2 = Deal.objects.create(title='کارت A2', tenant=self.company_a, owner=emp_both)
        deal_b2 = Deal.objects.create(title='کارت B2', tenant=self.company_b, owner=emp_both)
        self.client.force_login(emp_both)
        body = self.client.get(reverse('deals:board')).content.decode('utf-8')
        self.assertIn('کارت A2', body)
        self.assertNotIn('کارت B2', body)
        self.client.post(reverse('switch_company', args=[self.company_b.pk]))
        body = self.client.get(reverse('deals:board')).content.decode('utf-8')
        self.assertIn('کارت B2', body)
        self.assertNotIn('کارت A2', body)


class DealWorkflowTests(TestCase):
    """جابه‌جایی کارت، امتیاز مرحله‌ای/نهایی و واگذاری مالکیت."""

    def setUp(self):
        self.company_a = Company.objects.create(name='شرکت آ')
        self.manager_a = User.objects.create_user('boss.a', password=PASSWORD)
        add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        self.emp = User.objects.create_user('rep', password=PASSWORD)
        add_member(self.emp, self.company_a)

    def test_manager_moves_lost_deal_back(self):
        deal = Deal.objects.create(title='قرارداد بزرگ', owner=self.emp,
                                   stage=Deal.Stage.LOST, value=500)
        self.client.force_login(self.manager_a)
        resp = self.client.post(
            reverse('panel:move', args=[deal.pk]),
            {'stage': Deal.Stage.NEGOTIATION, 'next': reverse('panel:board')},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        deal.refresh_from_db()
        self.assertEqual(deal.stage, Deal.Stage.NEGOTIATION)

    def test_invalid_stage_rejected(self):
        deal = Deal.objects.create(title='بی‌مسئول')
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:move', args=[deal.pk]), {'stage': 'hack'})
        deal.refresh_from_db()
        self.assertEqual(deal.stage, Deal.Stage.LEAD)

    def test_scores_per_stage_and_final_auto(self):
        deal = Deal.objects.create(title='کارتابل امتیازدار', owner=self.emp,
                                   stage=Deal.Stage.NEGOTIATION)
        self.client.force_login(self.manager_a)
        for stage, score in (('lead', 8), ('contacted', 6), ('negotiation', 10)):
            self.client.post(
                reverse('panel:score', args=[deal.pk]),
                {'stage': stage, 'score': score, 'note': '', 'next': reverse('panel:board')},
            )
        self.assertEqual(deal.scores.count(), 3)
        deal.refresh_from_db()
        self.assertIsNone(deal.final_score) # تا پایان فرایند نهایی ساخته نمی‌شود
        self.client.post(
            reverse('panel:move', args=[deal.pk]),
            {'stage': Deal.Stage.WON, 'next': reverse('panel:board')},
        )
        deal.refresh_from_db()
        self.assertEqual(str(deal.final_score), '8.0')  # (8+6+10)/3

    def test_score_range_enforced(self):
        deal = Deal.objects.create(title='حد امتیاز')
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:score', args=[deal.pk]),
                         {'stage': 'lead', 'score': 99, 'note': ''})
        self.assertEqual(deal.scores.count(), 0)

    def test_score_delete_recalculates(self):
        deal = Deal.objects.create(title='بازمحاسبه', stage=Deal.Stage.WON)
        DealScore.objects.create(deal=deal, stage='lead', score=4)
        DealScore.objects.create(deal=deal, stage='won', score=10)
        deal.recalculate_final_score()
        self.assertEqual(str(deal.final_score), '7.0')
        self.client.force_login(self.manager_a)
        target = deal.scores.filter(stage='won').first()
        self.client.post(reverse('panel:score-delete', args=[deal.pk, target.pk]),
                         {'next': reverse('panel:scores')})
        deal.refresh_from_db()
        self.assertEqual(str(deal.final_score), '4.0')

    def test_score_update_replaces(self):
        deal = Deal.objects.create(title='ویرایش امتیاز', stage=Deal.Stage.LEAD)
        self.client.force_login(self.manager_a)
        for value in (3, 7):
            self.client.post(reverse('panel:score', args=[deal.pk]),
                             {'stage': 'lead', 'score': value, 'note': ''})
        self.assertEqual(deal.scores.count(), 1)
        self.assertEqual(deal.scores.first().score, 7)

    def test_assign_deal_to_another_seller(self):
        emp2 = User.objects.create_user('rep2', password=PASSWORD)
        add_member(emp2, self.company_a)
        deal = Deal.objects.create(title='کارتابل قابل انتقال', owner=self.emp)
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:assign', args=[deal.pk]),
                         {'owner': emp2.pk, 'next': reverse('panel:board')})
        deal.refresh_from_db()
        self.assertEqual(deal.owner, emp2)
        # فروشندهٔ قبلی دیگر آن را نمی‌بیند
        self.client.force_login(self.emp)
        self.client.get(reverse('deals:board'))  # پیام‌های فلش را مصرف می‌کند
        body = self.client.get(reverse('deals:board')).content.decode('utf-8')
        self.assertNotIn(f'data-id="{deal.pk}"', body)
        self.assertNotIn('کارتابل قابل انتقال', body)

    def test_employee_cannot_assign_own_deal(self):
        emp2 = User.objects.create_user('rep3', password=PASSWORD)
        add_member(emp2, self.company_a)
        self.client.force_login(self.emp)
        self.client.post(reverse('deals:create'), {
            'title': 'کارتابل خودش', 'company': '', 'contact': '', 'value': 10,
            'stage': 'lead', 'expected_close': '', 'notes': '', 'owner': emp2.pk,
        })
        deal = Deal.objects.get(title='کارتابل خودش')
        self.assertEqual(deal.owner, self.emp)  # owner دستور کارمند نادیده گرفته شد

    def test_all_panel_pages_render_for_manager(self):
        self.client.force_login(self.manager_a)
        for url in ('panel:dashboard', 'panel:team', 'panel:board',
                    'panel:tasks', 'panel:scores'):
            resp = self.client.get(reverse(url))
            self.assertEqual(resp.status_code, 200, f'{url} -> {resp.status_code}')

    def test_employee_file_page_renders(self):
        register(self.client, 'file-user')
        emp = User.objects.get(username='file-user')
        member = add_member(emp, self.company_a)
        Deal.objects.create(title='کارتابل پرونده', owner=emp, stage=Deal.Stage.WON)
        Task.objects.create(title='وظیفهٔ پرونده', assignee=emp)
        self.client.force_login(self.manager_a)
        resp = self.client.get(reverse('panel:employee', args=[member.pk]))
        self.assertEqual(resp.status_code, 200)


class TaskWorkflowTests(TestCase):
    """ایجاد وظیفه با تنانت، انتقال وظیفه و نظر مدیر."""

    def setUp(self):
        self.company_a = Company.objects.create(name='شرکت آ')
        self.manager_a = User.objects.create_user('boss.a', password=PASSWORD)
        add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        self.w1 = User.objects.create_user('worker1', password=PASSWORD)
        self.w2 = User.objects.create_user('worker2', password=PASSWORD)
        add_member(self.w1, self.company_a)
        add_member(self.w2, self.company_a)

    def test_create_task_and_reassign(self):
        self.client.force_login(self.manager_a)
        self.client.post(
            reverse('panel:task-create'),
            {'title': 'پیگیری فاکتور', 'due_date': '', 'priority': 'high',
             'assignee': self.w1.pk, 'contact': '', 'deal': '',
             'next': reverse('panel:tasks')},
            follow=True,
        )
        task = Task.objects.get(title='پیگیری فاکتور')
        self.assertEqual(task.assignee, self.w1)
        self.assertEqual(task.created_by, self.manager_a)
        self.assertEqual(task.tenant, self.company_a)  # تنانت = شرکت جاری
        # انتقال وظیفه از یک کارمند به کارمند دیگر
        self.client.post(reverse('panel:task-assign', args=[task.pk]),
                         {'assignee': self.w2.pk, 'next': reverse('panel:tasks')})
        task.refresh_from_db()
        self.assertEqual(task.assignee, self.w2)

    def test_manager_comments_on_task(self):
        task = Task.objects.create(title='زنگ بزن', assignee=self.w1)
        self.client.force_login(self.manager_a)
        self.client.post(reverse('panel:task-comment', args=[task.pk]),
                         {'body': 'قبل از ظهر تماس بگیر.', 'next': reverse('panel:tasks')})
        self.assertEqual(task.comments.count(), 1)
        comment = task.comments.first()
        self.assertEqual(comment.author, self.manager_a)
        self.assertEqual(comment.body, 'قبل از ظهر تماس بگیر.')


@override_settings(CALLAUDIT_AUTO_START_WORKER=False)
class BoardVoiceAuditTests(TestCase):
    """درخواست تطبیق ویس کارتابل از بورد مدیر + نمایش نتیجه روی کارت."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_tmp = tempfile.mkdtemp(prefix='board_voice_test_')
        cls._media_override = override_settings(MEDIA_ROOT=cls.media_tmp)
        cls._media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._media_override.disable()
        shutil.rmtree(cls.media_tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.company = Company.objects.create(name='داده‌پرداز آرش')
        self.manager = User.objects.create_user('boss_v', password=PASSWORD)
        add_member(self.manager, self.company, role=Role.MANAGER)
        self.seller = User.objects.create_user('rep_v', password=PASSWORD)
        add_member(self.seller, self.company)
        self.deal = Deal.objects.create(
            title='قرارداد CRM', owner=self.seller, tenant=self.company, value=90_000_000)

    def _put_folder_file(self, name='sample.mp3'):
        calls_dir = os.path.join(self.media_tmp, 'calls')
        os.makedirs(calls_dir, exist_ok=True)
        with open(os.path.join(calls_dir, name), 'wb') as fh:
            fh.write(b'fake-audio-bytes')

    def test_manager_upload_creates_pending_call(self):
        self.client.force_login(self.manager)
        resp = self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'audio': SimpleUploadedFile('call1.mp3', b'RIFFxxxx'),
             'next': reverse('panel:board')},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        call = CallSession.objects.get(deal=self.deal)
        self.assertEqual(call.status, CallSession.Status.PENDING)
        self.assertEqual(call.member_id, self.seller.pk)      # فروشندهٔ صاحب کارتابل
        self.assertEqual(call.tenant_id, self.company.pk)     # ایزولاسیون تنانت
        self.assertEqual(call.created_by_id, self.manager.pk)
        self.assertEqual(call.title, f'تطبیق ویس — {self.deal.title}')
        self.assertTrue(call.context_snapshot.get('deal'))    # اسنپ‌شات منجم شده
        self.assertTrue(call.audio.name.startswith('calls/'))

    def test_folder_audio_selection(self):
        self._put_folder_file()
        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'folder_audio': 'calls/sample.mp3', 'next': reverse('panel:board')},
        )
        call = CallSession.objects.get(deal=self.deal)
        self.assertEqual(call.audio.name, 'calls/sample.mp3')

    def test_no_audio_rejected(self):
        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'next': reverse('panel:board')},
        )
        self.assertEqual(CallSession.objects.count(), 0)

    def test_both_sources_rejected(self):
        self._put_folder_file('s2.mp3')
        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'audio': SimpleUploadedFile('a.mp3', b'y'),
             'folder_audio': 'calls/s2.mp3'},
        )
        self.assertEqual(CallSession.objects.count(), 0)

    def test_employee_blocked(self):
        self.client.force_login(self.seller)
        self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'audio': SimpleUploadedFile('a.mp3', b'y')},
        )
        self.assertEqual(CallSession.objects.count(), 0)

    def test_other_company_deal_guarded(self):
        other = Company.objects.create(name='گردشگری سفر نوین')
        mgr = User.objects.create_user('boss_other', password=PASSWORD)
        add_member(mgr, other, role=Role.MANAGER)
        self.client.force_login(mgr)
        self.client.post(
            reverse('panel:voice-audit', args=[self.deal.pk]),
            {'audio': SimpleUploadedFile('a.mp3', b'y')},
        )
        self.assertEqual(CallSession.objects.count(), 0)

    def test_board_shows_latest_verdict(self):
        CallSession.objects.create(
            tenant=self.company, deal=self.deal, member=self.seller,
            title='تماس پیگیری', status=CallSession.Status.DONE,
            verdict=CallSession.Verdict.MATCH,
            analysis_data={'score': 82, 'summary': 'مکالمه با کارتابل تطابق دارد.'},
        )
        self.client.force_login(self.manager)
        resp = self.client.get(reverse('panel:board'))
        self.assertContains(resp, 'تطابق ویس: دارد')
        self.assertContains(resp, 'گزارش تطبیق')
        self.assertContains(resp, '۸۲')
