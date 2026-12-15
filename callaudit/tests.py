# -*- coding: utf-8 -*-
"""تست‌های ماژول تحلیل مکالمات: دسترسی، آپلود/ورود از پوشه، اسنپ‌شات،
صف دوباره، حذف، ایزولاسیون تنانت و Endpoint وضعیت."""
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from deals.models import Deal
from tasks.models import Task, TaskComment

from .models import CallSession

PASSWORD = 'Sup3r-Secret!2026'


def add_member(user, company, role=Role.EMPLOYEE, status=Status.ACTIVE):
    return CompanyMember.objects.create(
        user=user, company=company, role=role, status=status,
        approved_at=timezone.now() if status == Status.ACTIVE else None,
    )


@override_settings(CALLAUDIT_AUTO_START_WORKER=False)
class CallAuditTests(TestCase):
    """MEDIA_ROOT موقت تا فایل‌های تست روی پوشهٔ واقعی media/calls نوشته نشوند."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_tmp = tempfile.mkdtemp(prefix='callaudit_test_')
        cls._media_override = override_settings(MEDIA_ROOT=cls.media_tmp)
        cls._media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._media_override.disable()
        shutil.rmtree(cls.media_tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.company_a = Company.objects.create(name='داده‌پرداز آرش')
        self.company_b = Company.objects.create(name='گروه صنعتی نور')
        self.manager_a = User.objects.create_user('boss_a', password=PASSWORD)
        add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        self.seller = User.objects.create_user(
            'seller_a', first_name='رضا', last_name='محد', password=PASSWORD)
        add_member(self.seller, self.company_a)
        self.boss_b = User.objects.create_user('boss_b', password=PASSWORD)
        add_member(self.boss_b, self.company_b, role=Role.MANAGER)
        self.deal = Deal.objects.create(
            title='فروش سازمانی نور', owner=self.seller, tenant=self.company_a,
            value=120_000_000, notes='مشتری روی تحویل دو هفته‌ای حساس است.')
        self.task = Task.objects.create(
            title='تماس پیگیری و اعلام قیمت', assignee=self.seller, deal=self.deal,
            tenant=self.company_a, due_date=timezone.localdate())
        TaskComment.objects.create(
            task=self.task, author=self.manager_a,
            body='حتماً تخفیف پلکانی و زمان تحویل دقیق اعلام شود.')
        self.client.force_login(self.manager_a)

    # ---------------------------------------------------- دسترسی

    def test_list_accessible_for_manager(self):
        resp = self.client.get(reverse('callaudit:list'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['active_page'], 'calls')

    def test_list_denied_for_employee(self):
        self.client.force_login(self.seller)
        resp = self.client.get(reverse('callaudit:list'))
        self.assertEqual(resp.status_code, 302)

    # ---------------------------------------------------- آپلود

    def test_upload_creates_pending_call_with_snapshot(self):
        resp = self.client.post(reverse('callaudit:upload'), {
            'title': 'تماس پیگیری با مشتری نور',
            'member': self.seller.pk,
            'deal': self.deal.pk,
            'task': self.task.pk,
            'audio': SimpleUploadedFile('sample.mp3', b'FAKEAUDIO' * 16,
                                        content_type='audio/mpeg'),
        }, follow=True)
        # follow → صفحهٔ جزئیات هم باید بدون خطا رندر شود
        self.assertEqual(resp.status_code, 200)
        call = CallSession.objects.get()
        self.assertEqual(call.status, CallSession.Status.PENDING)
        self.assertEqual(call.verdict, CallSession.Verdict.UNKNOWN)
        self.assertEqual(call.tenant_id, self.company_a.pk)
        self.assertEqual(call.created_by_id, self.manager_a.pk)
        self.assertTrue(call.audio.name.startswith('calls/'))
        self.assertTrue((Path(self.media_tmp) / call.audio.name).is_file())
        snap = call.context_snapshot
        self.assertEqual(snap['member']['name'], 'رضا محد')
        self.assertEqual(snap['deal']['title'], 'فروش سازمانی نور')
        self.assertEqual(snap['deal']['value'], 120_000_000)
        self.assertEqual(snap['task']['title'], 'تماس پیگیری و اعلام قیمت')
        self.assertEqual(len(snap['task']['comments']), 1)
        self.assertIn('پلکانی', snap['task']['comments'][0]['body'])

    def test_upload_rejects_unsupported_extension(self):
        resp = self.client.post(reverse('callaudit:upload'), {
            'audio': SimpleUploadedFile('note.txt', b'x'),
        })
        self.assertFalse(resp.context['form'].is_valid())
        self.assertEqual(CallSession.objects.count(), 0)

    # ---------------------------------------------------- ورود از پوشه

    def test_import_from_folder_and_duplicate_rejected(self):
        calls_dir = Path(self.media_tmp) / 'calls'
        calls_dir.mkdir(parents=True, exist_ok=True)
        (calls_dir / 'folder_sample.mp3').write_bytes(b'AUDIO')
        (calls_dir / 'ignore_me.txt').write_text('not audio')

        resp = self.client.get(reverse('callaudit:import'))
        choices = [c[0] for c in resp.context['form'].fields['audio'].choices]
        self.assertIn('calls/folder_sample.mp3', choices)
        self.assertNotIn('calls/ignore_me.txt', choices)

        resp = self.client.post(reverse('callaudit:import'), {
            'title': 'مکالمه از پوشه',
            'member': self.seller.pk,
            'deal': self.deal.pk,
            'task': self.task.pk,
            'audio': 'calls/folder_sample.mp3',
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(CallSession.objects.count(), 1)
        call = CallSession.objects.get()
        self.assertEqual(call.audio.name, 'calls/folder_sample.mp3')
        self.assertEqual(call.status, CallSession.Status.PENDING)

        # ورود دوبارهٔ همان فایل باید رد شود (به مکالمه‌ای متصل است)
        resp = self.client.post(reverse('callaudit:import'), {
            'audio': 'calls/folder_sample.mp3'})
        self.assertFalse(resp.context['form'].is_valid())
        self.assertEqual(CallSession.objects.count(), 1)

    # ---------------------------------------------------- چرخهٔ حیات

    def test_requeue_resets_error(self):
        call = CallSession.objects.create(
            tenant=self.company_a, title='خطاخورده', audio='calls/x.mp3',
            status=CallSession.Status.ERROR, error_message='Boom', deal=self.deal)
        resp = self.client.post(reverse('callaudit:requeue', args=[call.pk]),
                                follow=True)
        self.assertEqual(resp.status_code, 200)
        call.refresh_from_db()
        self.assertEqual(call.status, CallSession.Status.PENDING)
        self.assertEqual(call.error_message, '')

    def test_delete_keeps_audio_file(self):
        calls_dir = Path(self.media_tmp) / 'calls'
        calls_dir.mkdir(parents=True, exist_ok=True)
        (calls_dir / 'keep.mp3').write_bytes(b'AUDIO')
        call = CallSession.objects.create(
            tenant=self.company_a, title='حذفشدنی', audio='calls/keep.mp3')
        self.client.post(reverse('callaudit:delete', args=[call.pk]))
        self.assertEqual(CallSession.objects.count(), 0)
        self.assertTrue((calls_dir / 'keep.mp3').is_file())

    def test_status_endpoint_returns_json(self):
        call = CallSession.objects.create(
            tenant=self.company_a, title='s', audio='calls/s.mp3',
            verdict=CallSession.Verdict.MATCH)
        resp = self.client.get(reverse('callaudit:status', args=[call.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(),
                         {'status': 'pending', 'verdict': 'match'})

    # ---------------------------------------------------- ایزولاسیون تنانت

    def test_tenant_isolation(self):
        call = CallSession.objects.create(
            tenant=self.company_a, title='مکالمهٔ شرکت آ', audio='calls/a.mp3')

        self.client.force_login(self.boss_b)  # مدیر شرکت ب
        resp = self.client.get(reverse('callaudit:list'))
        self.assertEqual(len(resp.context['page_obj']), 0)
        resp = self.client.get(reverse('callaudit:detail', args=[call.pk]))
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get(reverse('callaudit:status', args=[call.pk]))
        self.assertEqual(resp.status_code, 404)

        su = User.objects.create_superuser('root', 'root@example.com', PASSWORD)
        self.client.force_login(su)
        resp = self.client.get(reverse('callaudit:list'))
        self.assertEqual(len(resp.context['page_obj']), 1)

    # ---------------------------------------------------- نمایش امتیاز

    def test_score_display(self):
        self.assertEqual(CallSession(analysis_data={'score': 87}).score_display, '87')
        self.assertEqual(CallSession(analysis_data={'score': 250}).score_display, '100')
        self.assertEqual(CallSession(analysis_data={}).score_display, '')
        self.assertEqual(CallSession(analysis_data={'score': 'abc'}).score_display, '')
