# -*- coding: utf-8 -*-
"""تستِ سطرِ تاریخچه برای خروجی Excel — قاعدهٔ «no audit ⇒ no export».

چرا این تست جدا است: فایلِ اکسل یک‌بار دانلود شود برنمی‌گردد؛ داده از مرزِ
سیستم بیرون می‌رود. پس هر مسیرِ دانلود باید *دقیقاً یک* سطر ``AuditLog``
به‌جا بگذارد، و هر مسیری که فایل نداد هیچ سطری نگذارد. این دو جهت از هم
جدا تست می‌شوند، چون خرابی‌شان متفاوت است:

- سطرِ *اضافه*: تاریخچه شلوغ می‌شود و برای حسابرس بی‌ارزش (نویز).
- سطرِ *کم*: کسی می‌تواند بی‌صدا خروجی بگیرد — نقصِ امنیتی است، نه
  صفحه‌آراییِ لاگ.

چهار حالتِ «فایل نداد» عمداً پوشش داده شده: بازدیدِ معمولی صفحه، ``403``
بی‌مجوز، ``400`` با فیلترِ خراب، و شکستِ خودِ ثبتِ لاگ. حالتِ آخر مهم‌ترین
آنهاست: اگر خطای لاگ خورده می‌شد (``try/except``) گیتِ واقعیِ خروجی‌گیری
از بین می‌رفت و فایل با وجودِ خرابیِ حسابرسی آزاد می‌شد.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from finreports.services import xlsx
from inventory.models import Product, StockBalance, Warehouse
from ledger.models import AccountRole, AuditLog, FiscalYear, MemberAccess

User = get_user_model()


def _grant(user, company, *perms):
    """یک نقش با این مجوزها می‌سازد و به کاربر می‌دهد؛ ``role`` برمی‌گرداند.

    نقشِ تازه به‌جای نقشِ سیستمی: تست باید مستقل از فهرست نقش‌های پیش‌فرض
    باشد تا اگر فردا مجوزی جابه‌جا شد، بی‌خبر نمانیم.
    """
    role = AccountRole.objects.create(
        company=company, name='نقش تست-' + perms[0], permissions=list(perms))
    member = CompanyMember.objects.filter(user=user, company=company).first()
    MemberAccess.objects.create(member=member, role=role)
    return role


class XlsxExportAuditTests(TestCase):
    """``?export=xlsx`` یک سطر تاریخچه دارد؛ ``refuse``/``403`` هیچ."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت نمونه')
        self.user = User.objects.create_user(username='viewer', password='x')
        self.member = CompanyMember.objects.create(user=self.user,
                                                   company=self.company,
                                                   status='active')
        self.client.force_login(self.user)
        self.url = reverse('finreports:stock_value')

    # --- کمک‌ها ----------------------------------------------------------
    def _viewer(self, *perms):
        return _grant(self.user, self.company, *perms)

    def _stock(self):
        """دو ماندهٔ انبار با ارزش ریالی — تا سطرِ لاگ «دادهٔ واقعی» داشته باشد.

        ``StockBalance`` از نظر مدل مشتق است، ولی صفحه فقط همین را می‌خواند
        (``stocksvc.stock_levels``)؛ ساختنِ تراکنشِ واقعی تست را از موضوعِ
        اصلی‌اش — سطرِ تاریخچه — دور می‌کرد.
        """
        FiscalYear.objects.create(company=self.company, name='۱۴۰۳',
                                  is_active=True, start_date=date(2025, 3, 21),
                                  end_date=date(2026, 3, 20))
        wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی',
                                      is_main=True)
        for i, value in enumerate((Decimal('1000000'), Decimal('2500000'))):
            product = Product.objects.create(company=self.company,
                                             sku=f'SKU-{i}', name=f'کالا {i}')
            StockBalance.objects.create(company=self.company, warehouse=wh,
                                        product=product, qty=Decimal(10),
                                        avg_cost=value, value=value * 10)
        return wh

    def _rows(self):
        return list(AuditLog.objects.filter(action='export').order_by('pk'))

    # --- تست‌ها ----------------------------------------------------------
    def test_download_writes_exactly_one_row(self):
        self._stock()
        self._viewer('report.view', 'report.export')
        resp = self.client.get(self.url, {'export': 'xlsx'},
                               HTTP_X_FORWARDED_FOR='10.0.0.7')
        self.assertEqual(resp.status_code, 200)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.action, AuditLog.Action.EXPORT)
        self.assertEqual(row.company_id, self.company.pk)
        self.assertEqual(row.user_id, self.user.pk)
        self.assertEqual(row.ip, '10.0.0.7')            # از XFF، نه «نمی‌دانم»
        self.assertEqual(row.model_name, xlsx.AUDIT_LABEL)
        self.assertLessEqual(len(row.model_name), 60)   # سقفِ فیلدِ model_name
        self.assertEqual(row.object_repr, 'ارزش ریالی موجودی')

    def test_each_download_gets_its_own_row(self):
        self._stock()
        self._viewer('report.view', 'report.export')
        self.client.get(self.url, {'export': 'xlsx'})
        self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(len(self._rows()), 2)

    def test_row_records_report_and_filters_not_money(self):
        wh = self._stock()
        self._viewer('report.view', 'report.export')
        # شمارهٔ انبار از دیتایِ خودِ تست می‌آید، نه عددِ ثابت: ``pk`` در
        # دیتابیسِ تست ترتیبی است و «۱» در هر اجرا انبارِ این تست نیست؛ عددِ
        # ثابت تست را بی‌صدا به مسیرِ «فیلترِ خراب» (۴۰۰ و بی‌لاگ) می‌برد.
        self.client.get(self.url, {'export': 'xlsx', 'warehouse': str(wh.pk)})
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.new_data['report'], f'stock-value-wh{wh.pk}')
        self.assertEqual(row.new_data['title'], 'ارزش ریالی موجودی')
        self.assertIn(f'warehouse={wh.pk}', row.new_data['filters'])
        self.assertTrue(row.new_data['sheets'])
        self.assertEqual(set(row.new_data),
                         {'report', 'title', 'filters', 'sheets', 'bytes'})
        self.assertGreater(row.new_data['bytes'], 0)
        # مقدارِ پول در تاریخچه نمی‌نشیند: ۱۰/۰۰۰/۰۰۰ در *فایل* است نه در لاگ.
        self.assertNotIn('10000000', str(row.new_data))
        self.assertNotIn('total_value', str(row.new_data))

    def test_filters_are_truncated_in_the_row(self):
        self._stock()
        self._viewer('report.view', 'report.export')
        self.client.get(self.url, {'export': 'xlsx', 'note': 'x' * 500})
        row = self._rows()[0]
        self.assertLessEqual(len(row.new_data['filters']), xlsx.FILTERS_MAX)

    def test_page_view_writes_no_row(self):
        self._stock()
        self._viewer('report.view', 'report.export')
        resp = self.client.get(self.url)                # بدون export
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._rows(), [])

    def test_forbidden_export_writes_no_row(self):
        self._stock()
        self._viewer('report.view')                     # report.export ندارد
        resp = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._rows(), [])

    def test_refused_export_writes_no_row(self):
        """فیلترِ خراب → ``400`` و بی‌لاگ (فایلی ساخته نشده که لاگ بخواهد)."""
        self._viewer('report.view', 'report.financial', 'report.export')
        resp = self.client.get(reverse('finreports:pnl'),
                               {'export': 'xlsx', 'start': 'نه-تاریخ'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._rows(), [])

    def test_broken_audit_closes_the_export(self):
        """شکستِ ثبتِ لاگ = بسته‌شدنِ خروجی (نه لاگِ خورده‌شده و فایلِ آزاد)."""
        self._stock()
        self._viewer('report.view', 'report.export')
        with mock.patch('finreports.services.xlsx.log_event',
                        side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(self._rows(), [])              # سطرِ نیمه‌کاره هم نمانده

    def test_no_view_permission_no_audit(self):
        """بی‌مجوزِ دیدن → ``403`` و بی‌لاگ (گیت قبل از هر چیز است)."""
        self._stock()
        self._viewer('report.export')                   # report.view ندارد
        resp = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._rows(), [])
