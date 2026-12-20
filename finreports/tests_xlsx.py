# -*- coding: utf-8 -*-
"""تستِ خروجی Excel گزارش‌ها (منطبق با API واقعی ``services/xlsx.py``)."""
import io
from decimal import Decimal

import uuid

import openpyxl
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from ledger.models import AccountRole, MemberAccess
from ledger.tests import LedgerTestMixin

from .services import xlsx

User = get_user_model()


def sheet(name='تراز', headers=('کد', 'حساب', 'بدهکار'), rows=None, money=(2,)):
    return {'name': name, 'headers': list(headers),
            'rows': rows if rows is not None else [['1101', '=1+1', Decimal('1000')]],
            'money': money}


class PureTests(SimpleTestCase):
    def test_wants(self):
        rf = RequestFactory()
        self.assertTrue(xlsx.wants(rf.get('/r/?export=xlsx')))
        self.assertFalse(xlsx.wants(rf.get('/r/')))
        self.assertFalse(xlsx.wants(rf.get('/r/?export=pdf')))

    def test_sheet_title(self):
        self.assertEqual(xlsx.sheet_title('فروش/اجاره[۱۴۰۴]*'), 'فروشاجاره۱۴۰۴')
        self.assertEqual(xlsx.sheet_title('   '), 'گزارش')
        self.assertEqual(len(xlsx.sheet_title('ا' * 50)), 31)


class NumTests(SimpleTestCase):
    def test_num(self):
        self.assertEqual(xlsx._num(Decimal('1500')), 1500)
        self.assertIsInstance(xlsx._num(Decimal('250.50')), float)
        self.assertEqual(xlsx._num('1,500'), 1500)
        self.assertIsNone(xlsx._num(None))
        self.assertIsNone(xlsx._num(''))
        self.assertIsNone(xlsx._num('abc'))
        self.assertIsNone(xlsx._num(True))
        self.assertEqual(xlsx._text(None), '')


class WorkbookTests(SimpleTestCase):
    """فایل واقعی با openpyxl باز می‌شود — «بدون استثنا» به‌تنهایی کافی نیست."""
    def _bytes(self, spec):
        buf = io.BytesIO()
        xlsx.build([spec], title='تراز آزمایشی').save(buf)
        return buf.getvalue()

    def test_layout(self):
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(sheet()))).worksheets[0]
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'تراز آزمایشی')
        self.assertIn('ساخته‌شده', ws['A2'].value)
        self.assertEqual([c.value for c in ws[4]], ['کد', 'حساب', 'بدهکار'])
        self.assertEqual(ws.freeze_panes, 'A5')

    def test_money_and_text(self):
        spec = sheet()
        spec['totals'] = [['جمع', '', Decimal('1000')]]
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(spec))).worksheets[0]
        self.assertEqual(ws['C5'].value, 1000)
        self.assertEqual(ws['C5'].number_format, xlsx.MONEY_FMT)
        self.assertEqual(ws['B5'].value, '=1+1')
        self.assertNotEqual(ws['B5'].data_type, 'f')
        self.assertEqual(ws['A6'].value, 'جمع')


class ExportViewTests(LedgerTestMixin, TestCase):
    """مسیر کامل: فایل واقعی + نشکستن مسیر HTML + گیت مجوز."""

    def setUp(self):
        super().setUp()
        self.url = reverse('finreports:trial_balance')
        self._grant(['report.view', 'report.export'])

    def _grant(self, perms):
        """کاربرِ «غیرسوپریوزر» با نقشِ حسابداریِ داده‌شده + عضویت فعال شرکت.

        بدون عضویت فعال، ``_resolve_company`` شرکت را پیدا نمی‌کند و صفحه با
        «شرکت انتخاب نشده» پاسخ می‌دهد — یعنی تستِ مجوز بی‌معنی می‌شود.
        """
        self.user.is_superuser = False
        self.user.save()
        member, _ = CompanyMember.objects.get_or_create(
            user=self.user, company=self.company,
            defaults={'role': Role.EMPLOYEE, 'status': Status.ACTIVE})
        member.role, member.status = Role.EMPLOYEE, Status.ACTIVE
        member.save(update_fields=['role', 'status'])
        role = AccountRole.objects.create(
            company=self.company, name=f'نقش تست {uuid.uuid4().hex[:8]}',
            permissions=list(perms))
        MemberAccess.objects.filter(member=member).delete()
        MemberAccess.objects.create(member=member, role=role)
        self.client.force_login(self.user)

    def test_html_default(self):
        """بدون ``export`` همان صفحهٔ HTML — رفتار پیشین نباید عوض شود."""
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_unknown_export_ignored(self):
        """``export=pdf`` فایل نمی‌سازد؛ صفحه عادی می‌ماند (نه ۵۰۰ و نه ۴۰۴)."""
        r = self.client.get(self.url, {'export': 'pdf'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_xlsx_download(self):
        r = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], xlsx.CONTENT_TYPE)
        self.assertIn("filename*=UTF-8''", r['Content-Disposition'])
        self.assertEqual(r['Cache-Control'], 'no-store')
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).worksheets[0]
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'تراز آزمایشی')

    def test_button_only_with_perm(self):
        body = self.client.get(self.url).content.decode()
        self.assertIn('خروجی Excel', body)
        self.assertIn('export=xlsx', body)
        self._grant(['report.view'])
        self.assertNotIn('خروجی Excel', self.client.get(self.url).content.decode())

    def test_export_requires_perm(self):
        self._grant(['report.view'])          # دیدن بله، بیرون‌بردن نه
        r = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(r.status_code, 403)
