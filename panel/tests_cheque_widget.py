# -*- coding: utf-8 -*-
"""کارت سررسید چک در داشبورد پنل مدیریت — گیت مجوز و محدودهٔ شرکت.

نکتهٔ مهم در طراحی این تست‌ها: ورودیِ خودِ داشبورد پنل ``@manager_required``
است، پس هرکس آن را می‌بیند *مدیر* شرکت است — و مدیر طبق سیگنال ``ledger``
نقش سیستمی «مدیر شرکت» با مجوز ``'*'`` می‌گیرد. بنابراین «کارمند بدون مجوز»
هرگز به این صفحه نمی‌رسد و نمی‌تواند تستِ گیت باشد.

گیتِ واقعیِ کارت ``user_can(..., 'cheque.view')`` است نه ``is_manager``؛
این‌جا همان را با دو سناریوی ممکن در پنل می‌سنجیم:

1. مدیری که نقش حسابداری‌اش عمداً ``cheque.view`` ندارد → کارت پریده.
2. مدیری که کلاً ``MemberAccess`` ندارد (دسترسی حسابداری سلب شده) → کارت پریده.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from dashboard.views import cheque_widget
from ledger.services.access import revoke
from ledger.services.fiscal import create_fiscal_year

User = get_user_model()
PASSWORD = 'Sup3r-Secret!2026'
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
CARD_HEADING = 'سررسید چک\u200cها'  # با نیم‌فاصله، مثل خود تمپلیت


class PanelChequeCardTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='شرکت پنل')
        self.boss = User.objects.create_user('boss.panel', password=PASSWORD)
        self.member = CompanyMember.objects.create(
            user=self.boss, company=self.company, role=Role.MANAGER,
            status=Status.ACTIVE, approved_by=self.boss,
            approved_at=timezone.now(),
        )
        # مالکیت + نقش مدیر: هر دو مسیر ``is_manager`` را پوشش می‌دهند.
        self.company.owner = self.boss
        self.company.save(update_fields=['owner'])
        create_fiscal_year(self.company, self.boss, '۱۴۰۴', FY_START, FY_END)
        self.client.force_login(self.boss)

    def _set_perms(self, *perms):
        """مجوزهای نقشِ همین عضو را عوض می‌کند (بدون ساخت MemberAccess دوم).

        ``MemberAccess.member`` یک‌به‌یک است، پس ساختن دسترسیِ جدید برای همان
        عضو ``IntegrityError`` می‌دهد؛ نقشِ سیستمیِ خودِ عضو را دستکاری می‌کنیم.
        """
        role = self.member.ledger_access.role
        role.permissions = list(perms)
        role.save(update_fields=['permissions'])
        return role

    def _dashboard(self):
        r = self.client.get(reverse('panel:dashboard'))
        self.assertEqual(r.status_code, 200, r.content.decode()[-800:])
        return r

    # --- تست‌ها ---

    def test_manager_gets_manager_role_by_signal(self):
        """پیش‌فرضِ مدیر: سیگنال ledger دسترسی ``*`` داده — کارت هست."""
        self.assertIsNotNone(self.member.ledger_access)
        self.assertIn('*', self.member.ledger_access.role.permissions)
        r = self._dashboard()
        self.assertIsNotNone(r.context['cheque_widget'])
        self.assertIn(CARD_HEADING, r.content.decode())

    def test_card_hidden_without_cheque_view(self):
        """مدیر بدون ``cheque.view`` هیچ اثری از کارت نمی‌بیند.

        گیتِ کارت به ``is_manager`` نگاه نمی‌کند: اگر نقش حسابداریِ مدیر از
        ``'*'`` به یک مجوزِ بی‌ربط برگردد، تعیین‌کننده فقط لایهٔ مجوز است.
        """
        self._set_perms('voucher.view')
        r = self._dashboard()
        self.assertEqual(r.status_code, 200)  # خودش مدیر است: صفحه باز می‌شود
        self.assertIsNone(r.context['cheque_widget'])
        self.assertNotIn(CARD_HEADING, r.content.decode())

    def test_card_hidden_when_ledger_access_revoked(self):
        """سلب کامل دسترسی حسابداری (fallback امن) → کارت پریده."""
        revoke(self.member)
        r = self._dashboard()
        self.assertIsNone(r.context['cheque_widget'])
        self.assertNotIn(CARD_HEADING, r.content.decode())

    def test_card_shown_with_cheque_view(self):
        """با مجوز، کارت می‌آید (حتی وقتی چکی نیست — سطر «چیزی نیست»)."""
        self._set_perms('cheque.view')
        r = self._dashboard()
        widget = r.context['cheque_widget']
        self.assertIsNotNone(widget)
        body = r.content.decode()
        self.assertIn(CARD_HEADING, body)
        self.assertIn('گزارش سررسید', body)
        # هیچ چکی نساخته‌ایم: باید سطر خالی باشد نه عدد بی‌مصرف.
        self.assertEqual(widget['items'], [])

    def test_superuser_without_company_gets_nothing(self):
        """سوپرکاربر شرکت معلوم ندارد → ویجت ``None``، نه جمع همه‌شرکت‌ها."""
        root = User.objects.create_user('root.panel', password=PASSWORD,
                                        is_superuser=True, is_staff=True)
        self.client.force_login(root)
        r = self._dashboard()
        self.assertIsNone(r.context['cheque_widget'])
        self.assertNotIn(CARD_HEADING, r.content.decode())
        self.assertIsNone(cheque_widget(root, None))
