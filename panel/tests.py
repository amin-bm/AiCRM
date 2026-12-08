"""سناریوی کامل چندکاربره: ثبت‌نام، تأیید با کد، سطح دسترسی، امتیاز و واگذاری."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import CODE_ALPHABET, CODE_LENGTH, UserProfile
from deals.models import Deal, DealScore
from tasks.models import Task, TaskComment

PASSWORD = 'Sup3r-Secret!2026'


def register(client, username, role, **extra):
    """ثبت‌نام از روی فرم واقعی و برگرداندن پاسخ.

    چون ویوی ثبت‌نام کاربر را لاگین می‌کند، برای ثبت‌نام بعدی حتماً
    باید خارج شد؛ وگرنه درخواست به داشبورد ریدایرکت می‌شود.
    """
    client.logout()
    data = {
        'username': username,
        'first_name': extra.get('first_name', ''),
        'last_name': extra.get('last_name', ''),
        'email': extra.get('email', ''),
        'role': role,
        'position': extra.get('position', ''),
        'phone': extra.get('phone', ''),
        'password1': PASSWORD,
        'password2': PASSWORD,
    }
    return client.post(reverse('register'), data)


class TeamWorkflowTests(TestCase):
    """چرخهٔ کامل یک شرکت چند فروشنده‌ای."""

    def setUp(self):
        self.manager = User.objects.create_user('boss', password=PASSWORD, is_superuser=True)
        self.manager_profile = self.manager.profile

    # ---------------------------------------------------- ثبت‌نام و کد عضویت

    def test_manager_registers_and_lands_on_panel(self):
        client = self.client
        response = register(client, 'owner1', UserProfile.Role.MANAGER, first_name='علی', last_name='مدیر')
        self.assertRedirects(response, reverse('panel:dashboard'), target_status_code=200)
        profile = User.objects.get(username='owner1').profile
        self.assertEqual(profile.role, UserProfile.Role.MANAGER)
        self.assertEqual(profile.status, UserProfile.Status.ACTIVE)
        self.assertIsNone(profile.join_code)  # مدیر کد عضویت نمی‌خواهد

    def test_employee_registers_gets_unique_code_and_waits(self):
        client = self.client
        response = register(client, 'ali', UserProfile.Role.EMPLOYEE, position='فروشنده ارشد')
        self.assertRedirects(response, reverse('pending'), target_status_code=200)

        profile = User.objects.get(username='ali').profile
        self.assertEqual(profile.role, UserProfile.Role.EMPLOYEE)
        self.assertEqual(profile.status, UserProfile.Status.PENDING)
        self.assertIsNotNone(profile.join_code)
        self.assertEqual(len(profile.join_code), CODE_LENGTH)
        self.assertTrue(set(profile.join_code) <= set(CODE_ALPHABET))
        self.assertEqual(profile.position, 'فروشنده ارشد')

    def test_join_codes_are_unique_and_unambiguous(self):
        for i in range(6):
            register(self.client, f'sales{i}', UserProfile.Role.EMPLOYEE)
        codes = list(
            UserProfile.objects.filter(role=UserProfile.Role.EMPLOYEE).values_list('join_code', flat=True)
        )
        self.assertEqual(len(codes), len(set(codes)), 'کد عضویت تکراری تولید شده است')
        for code in codes:
            self.assertFalse(set(code) & set('OIL01'), f'کد مبهم: {code}')

    def test_pending_employee_is_blocked_from_app(self):
        register(self.client, 'waiting', UserProfile.Role.EMPLOYEE)
        self.client.force_login(User.objects.get(username='waiting'))

        response = self.client.get(reverse('dashboard'))
        self.assertRedirects(response, reverse('pending'), target_status_code=200)
        # صفحهٔ انتظار خودش در لیست معاف است
        self.assertEqual(self.client.get(reverse('pending')).status_code, 200)

    # ------------------------------------------------- تأیید توسط مدیر

    def test_manager_approves_employee_with_join_code(self):
        register(self.client, 'sara', UserProfile.Role.EMPLOYEE)
        employee = User.objects.get(username='sara')
        code = employee.profile.join_code

        self.client.force_login(self.manager)
        response = self.client.post(
            reverse('panel:add'), {'code': code}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        employee.profile.refresh_from_db()
        self.assertEqual(employee.profile.status, UserProfile.Status.ACTIVE)
        self.assertEqual(employee.profile.approved_by, self.manager)
        self.assertIsNotNone(employee.profile.approved_at)

        # حالا کارمند داخل برنامه راه دارد
        self.client.force_login(employee)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)

    def test_manager_rejects_wrong_code(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse('panel:add'), {'code': 'ZZZZZZZZ'}, follow=True)
        messages = [m.message for m in response.context['messages']]
        self.assertTrue(any('پیدا نشد' in m for m in messages), messages)

    def test_blocked_employee_loses_access(self):
        register(self.client, 'blocked1', UserProfile.Role.EMPLOYEE)
        employee = User.objects.get(username='blocked1')

        self.client.force_login(self.manager)
        url = reverse('panel:status', args=[employee.profile.pk])
        self.client.post(url, follow=True)  # pending -> active
        employee.profile.refresh_from_db()
        self.assertEqual(employee.profile.status, UserProfile.Status.ACTIVE)

        self.client.post(url, follow=True)  # active -> blocked
        employee.profile.refresh_from_db()
        self.assertEqual(employee.profile.status, UserProfile.Status.BLOCKED)

        self.client.force_login(employee)
        self.assertRedirects(self.client.get(reverse('tasks:list')), reverse('pending'), target_status_code=200)

    def test_manager_cannot_lock_themselves_out(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse('panel:status', args=[self.manager_profile.pk]), follow=True
        )
        self.manager_profile.refresh_from_db()
        self.assertEqual(self.manager_profile.status, UserProfile.Status.ACTIVE)

    # ---------------------------------------------------- سطح دسترسی

    def test_employee_only_sees_own_deals(self):
        register(self.client, 'seller1', UserProfile.Role.EMPLOYEE)
        register(self.client, 'seller2', UserProfile.Role.EMPLOYEE)
        one = User.objects.get(username='seller1')
        two = User.objects.get(username='seller2')
        for user in (one, two):
            user.profile.status = UserProfile.Status.ACTIVE
            user.profile.save(update_fields=['status', 'updated_at'])

        deal_one = Deal.objects.create(title='کارتابل سارا', owner=one, value=100)
        deal_two = Deal.objects.create(title='کارتابل علی', owner=two, value=200)

        self.client.force_login(one)
        board = self.client.get(reverse('deals:board'))
        body = board.content.decode('utf-8')
        self.assertIn('کارتابل سارا', body)
        self.assertNotIn('کارتابل علی', body)

        # کارمند نمی‌تواند کارتابل دیگری را ویرایش یا حذف کند
        self.client.post(reverse('deals:update', args=[deal_two.pk]), {'title': 'هک'})
        deal_two.refresh_from_db()
        self.assertEqual(deal_two.title, 'کارتابل علی')

        self.client.post(reverse('deals:delete', args=[deal_two.pk]))
        self.assertTrue(Deal.objects.filter(pk=deal_two.pk).exists())

        # مدیر همه را می‌بیند
        self.client.force_login(self.manager)
        body = self.client.get(reverse('deals:board')).content.decode('utf-8')
        self.assertIn('کارتابل سارا', body)
        self.assertIn('کارتابل علی', body)

    def test_employee_cannot_open_manager_panel(self):
        register(self.client, 'plain', UserProfile.Role.EMPLOYEE)
        employee = User.objects.get(username='plain')
        employee.profile.status = UserProfile.Status.ACTIVE
        employee.profile.save(update_fields=['status', 'updated_at'])

        self.client.force_login(employee)
        for url in ('panel:dashboard', 'panel:team', 'panel:board', 'panel:tasks', 'panel:scores'):
            response = self.client.get(reverse(url))
            self.assertRedirects(response, reverse('dashboard'), target_status_code=200, msg_prefix=url)

    # ------------------------------------------- تغییر جایگاه کارتابل

    def test_manager_moves_lost_deal_back_to_negotiation(self):
        register(self.client, 'rep', UserProfile.Role.EMPLOYEE)
        rep = User.objects.get(username='rep')
        rep.profile.status = UserProfile.Status.ACTIVE
        rep.profile.save(update_fields=['status', 'updated_at'])
        deal = Deal.objects.create(title='قرارداد بزرگ', owner=rep, stage=Deal.Stage.LOST, value=500)

        self.client.force_login(self.manager)
        response = self.client.post(
            reverse('panel:move', args=[deal.pk]),
            {'stage': Deal.Stage.NEGOTIATION, 'next': reverse('panel:board')},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        deal.refresh_from_db()
        self.assertEqual(deal.stage, Deal.Stage.NEGOTIATION)

    def test_manager_rejects_invalid_stage(self):
        deal = Deal.objects.create(title='بی‌مسئول')
        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:move', args=[deal.pk]),
            {'stage': 'hack', 'next': reverse('panel:board')},
        )
        deal.refresh_from_db()
        self.assertEqual(deal.stage, Deal.Stage.LEAD)

    # ------------------------------------------------- امتیاز و امتیاز نهایی

    def test_scores_are_per_stage_and_final_is_auto(self):
        register(self.client, 'scored', UserProfile.Role.EMPLOYEE)
        rep = User.objects.get(username='scored')
        rep.profile.status = UserProfile.Status.ACTIVE
        rep.profile.save(update_fields=['status', 'updated_at'])
        deal = Deal.objects.create(title='کارتابل امتیازدار', owner=rep, stage=Deal.Stage.NEGOTIATION)

        self.client.force_login(self.manager)
        for stage, score in (('lead', 8), ('contacted', 6), ('negotiation', 10)):
            self.client.post(
                reverse('panel:score', args=[deal.pk]),
                {'stage': stage, 'score': score, 'note': '', 'next': reverse('panel:board')},
            )
        self.assertEqual(deal.scores.count(), 3)

        # تا وقتی کارتابل تمام نشده، امتیاز نهایی ساخته نمی‌شود
        deal.refresh_from_db()
        self.assertIsNone(deal.final_score)

        # پایان فرایند -> امتیاز نهایی = میانگین مراحل
        self.client.post(
            reverse('panel:move', args=[deal.pk]),
            {'stage': Deal.Stage.WON, 'next': reverse('panel:board')},
        )
        deal.refresh_from_db()
        self.assertEqual(str(deal.final_score), '8.0')  # (8+6+10)/3 = 8.0

    def test_score_range_is_enforced(self):
        deal = Deal.objects.create(title='حد امتیاز')
        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:score', args=[deal.pk]),
            {'stage': 'lead', 'score': 99, 'note': '', 'next': reverse('panel:board')},
        )
        self.assertEqual(deal.scores.count(), 0)

    def test_deleting_a_score_recalculates_final(self):
        deal = Deal.objects.create(title='بازمحاسبه', stage=Deal.Stage.WON)
        DealScore.objects.create(deal=deal, stage='lead', score=4)
        DealScore.objects.create(deal=deal, stage='won', score=10)
        deal.recalculate_final_score()
        self.assertEqual(str(deal.final_score), '7.0')

        self.client.force_login(self.manager)
        target = deal.scores.filter(stage='won').first()
        self.client.post(
            reverse('panel:score-delete', args=[deal.pk, target.pk]),
            {'next': reverse('panel:scores')},
        )
        deal.refresh_from_db()
        self.assertEqual(str(deal.final_score), '4.0')

    def test_score_update_replaces_instead_of_duplicating(self):
        deal = Deal.objects.create(title='ویرایش امتیاز', stage=Deal.Stage.LEAD)
        self.client.force_login(self.manager)
        for value in (3, 7):
            self.client.post(
                reverse('panel:score', args=[deal.pk]),
                {'stage': 'lead', 'score': value, 'note': '', 'next': reverse('panel:board')},
            )
        self.assertEqual(deal.scores.count(), 1)
        self.assertEqual(deal.scores.first().score, 7)

    # --------------------------------------------------- وظایف و واگذاری

    def test_manager_creates_task_and_reassigns_it(self):
        register(self.client, 'worker1', UserProfile.Role.EMPLOYEE)
        register(self.client, 'worker2', UserProfile.Role.EMPLOYEE)
        first = User.objects.get(username='worker1')
        second = User.objects.get(username='worker2')
        for user in (first, second):
            user.profile.status = UserProfile.Status.ACTIVE
            user.profile.save(update_fields=['status', 'updated_at'])

        self.client.force_login(self.manager)
        response = self.client.post(
            reverse('panel:task-create'),
            {'title': 'پیگیری فاکتور', 'due_date': '', 'priority': 'high',
             'assignee': first.pk, 'contact': '', 'deal': '', 'next': reverse('panel:tasks')},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        task = Task.objects.get(title='پیگیری فاکتور')
        self.assertEqual(task.assignee, first)
        self.assertEqual(task.created_by, self.manager)

        # انتقال وظیفه از یک کارمند به کارمند دیگر
        self.client.post(
            reverse('panel:task-assign', args=[task.pk]),
            {'assignee': second.pk, 'next': reverse('panel:tasks')},
        )
        task.refresh_from_db()
        self.assertEqual(task.assignee, second)
        self.assertNotEqual(task.assignee, first)

    def test_manager_comments_on_task(self):
        register(self.client, 'commentee', UserProfile.Role.EMPLOYEE)
        rep = User.objects.get(username='commentee')
        rep.profile.status = UserProfile.Status.ACTIVE
        rep.profile.save(update_fields=['status', 'updated_at'])
        task = Task.objects.create(title='زنگ بزن', assignee=rep)

        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:task-comment', args=[task.pk]),
            {'body': 'قبل از ظهر تماس بگیر.', 'next': reverse('panel:tasks')},
        )
        self.assertEqual(task.comments.count(), 1)
        comment = task.comments.first()
        self.assertEqual(comment.author, self.manager)
        self.assertEqual(comment.body, 'قبل از ظهر تماس بگیر.')

    def test_assigning_deal_to_another_seller(self):
        register(self.client, 'old-owner', UserProfile.Role.EMPLOYEE)
        register(self.client, 'new-owner', UserProfile.Role.EMPLOYEE)
        old = User.objects.get(username='old-owner')
        new = User.objects.get(username='new-owner')
        # مدیر باید اول هر دو فروشنده را تأیید کرده باشد، وگرنه قابل انتساب نیستند.
        for employee in (old, new):
            employee.profile.status = UserProfile.Status.ACTIVE
            employee.profile.save(update_fields=['status', 'updated_at'])
        deal = Deal.objects.create(title='کارتابل قابل انتقال', owner=old)

        self.client.force_login(self.manager)
        self.client.post(
            reverse('panel:assign', args=[deal.pk]),
            {'owner': new.pk, 'next': reverse('panel:board')},
        )
        deal.refresh_from_db()
        self.assertEqual(deal.owner, new)

        # فروشندهٔ قبلی دیگر آن را نمی‌بیند (روی کارت هم نیست، روی شمارش ستون‌ها هم نه)
        self.client.force_login(old)
        self.client.get(reverse('deals:board'))  # پیام‌های فلش مدیر را مصرف می‌کند
        body = self.client.get(reverse('deals:board')).content.decode('utf-8')
        self.assertNotIn(f'data-id="{deal.pk}"', body)
        self.assertNotIn('کارتابل قابل انتقال', body)

    def test_employee_cannot_assign_own_deal(self):
        register(self.client, 'self1', UserProfile.Role.EMPLOYEE)
        register(self.client, 'self2', UserProfile.Role.EMPLOYEE)
        one = User.objects.get(username='self1')
        two = User.objects.get(username='self2')
        for user in (one, two):
            user.profile.status = UserProfile.Status.ACTIVE
            user.profile.save(update_fields=['status', 'updated_at'])

        self.client.force_login(one)
        self.client.post(
            reverse('deals:create'),
            {'title': 'کارتابل خودش', 'company': '', 'contact': '', 'value': 10,
             'stage': 'lead', 'expected_close': '', 'notes': '', 'owner': two.pk},
        )
        deal = Deal.objects.get(title='کارتابل خودش')
        self.assertEqual(deal.owner, one)  # owner دستورِ کارمند نادیده گرفته شد

    # ------------------------------------------------------- بقیهٔ صفحات

    def test_all_panel_pages_render_for_manager(self):
        self.client.force_login(self.manager)
        for url in ('panel:dashboard', 'panel:team', 'panel:board', 'panel:tasks', 'panel:scores'):
            response = self.client.get(reverse(url))
            self.assertEqual(response.status_code, 200, f'{url} -> {response.status_code}')

    def test_employee_file_page_renders(self):
        register(self.client, 'file-user', UserProfile.Role.EMPLOYEE)
        employee = User.objects.get(username='file-user')
        Deal.objects.create(title='کارتابل پرونده', owner=employee, stage=Deal.Stage.WON)
        Task.objects.create(title='وظیفهٔ پرونده', assignee=employee)

        self.client.force_login(self.manager)
        response = self.client.get(reverse('panel:employee', args=[employee.profile.pk]))
        self.assertEqual(response.status_code, 200)

    def test_regen_code_invalidates_old_code(self):
        register(self.client, 'regen', UserProfile.Role.EMPLOYEE)
        employee = User.objects.get(username='regen')
        old_code = employee.profile.join_code

        self.client.force_login(self.manager)
        self.client.post(reverse('panel:code', args=[employee.profile.pk]), follow=True)
        employee.profile.refresh_from_db()
        self.assertNotEqual(employee.profile.join_code, old_code)

        # کد قبلی دیگر کار نمی‌کند
        self.client.post(reverse('panel:add'), {'code': old_code}, follow=True)
        employee.profile.refresh_from_db()
        self.assertNotEqual(employee.profile.status, UserProfile.Status.ACTIVE)

    def test_legacy_superuser_is_manager(self):
        self.assertEqual(self.manager_profile.role, UserProfile.Role.MANAGER)
        self.assertEqual(self.manager_profile.status, UserProfile.Status.ACTIVE)
        self.assertIsNone(self.manager_profile.join_code)
