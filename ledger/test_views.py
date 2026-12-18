# -*- coding: utf-8 -*-
"""تست ویوهای اسناد: جریان کامل ساخت→نهایی→برگشت + گیت‌های مجوز."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from companies.models import Company
from ledger.models import Account, Voucher
from ledger.services.fiscal import create_fiscal_year
from ledger.views import PAGE_SIZE


class VoucherViewsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='root', password='x12345!')
        self.user.is_superuser = True
        self.user.is_staff = True
        self.user.save()
        self.client.login(username='root', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.cash = Account.objects.create(company=self.company, code='1101',
                                           name='بانک', type=Account.Type.ASSET,
                                           nature=Account.Nature.DEBIT)
        self.sales = Account.objects.create(company=self.company, code='4001',
                                            name='فروش', type=Account.Type.INCOME,
                                            nature=Account.Nature.CREDIT)

    def _post_data(self, debit='100000', credit='100000', fy=None):
        return {
            'fiscal_year': str((fy or self.fy).pk),
            'date': '2026-04-01',
            'voucher_type': 'general',
            'description': 'سند آزمایشی',
            'line_account': [str(self.cash.pk), str(self.sales.pk)],
            'line_debit': [debit, '0'],
            'line_credit': ['0', credit],
            'line_description': ['', 'فروش نقدی'],
        }

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        r = self.client.get(reverse('ledger:voucher_list'))
        self.assertEqual(r.status_code, 302)

    def test_user_without_company_redirected(self):
        plain = get_user_model().objects.create_user(username='plain', password='x12345!')
        self.client.login(username='plain', password='x12345!')
        r = self.client.get(reverse('ledger:voucher_list'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Voucher.objects.count(), 0)

    def test_create_list_detail_flow(self):
        r = self.client.post(reverse('ledger:voucher_create'), self._post_data())
        self.assertEqual(r.status_code, 302)
        v = Voucher.objects.get()
        self.assertEqual(v.status, Voucher.Status.DRAFT)
        self.assertIsNone(v.number)
        r = self.client.get(reverse('ledger:voucher_detail', args=[v.pk]))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('ledger:voucher_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'پیش‌نویس')

    def test_unbalanced_post_rejected(self):
        r = self.client.post(reverse('ledger:voucher_create'),
                             self._post_data(debit='100', credit='99'))
        self.assertEqual(r.status_code, 200)  # فرم دوباره نمایش داده می‌شود
        self.assertEqual(Voucher.objects.count(), 0)
        self.assertTrue(r.context['errors'])

    def test_finalize_then_edit_blocked(self):
        self.client.post(reverse('ledger:voucher_create'), self._post_data())
        v = Voucher.objects.get()
        r = self.client.post(reverse('ledger:voucher_finalize', args=[v.pk]))
        self.assertEqual(r.status_code, 302)
        v.refresh_from_db()
        self.assertEqual(v.status, Voucher.Status.FINAL)
        self.assertEqual(v.number, 1)
        r = self.client.post(reverse('ledger:voucher_update', args=[v.pk]),
                             self._post_data(debit='5', credit='5'))
        self.assertEqual(r.status_code, 302)  # منصرف شد
        v.refresh_from_db()
        self.assertEqual(str(v.total_debit), '100000.00')

    def test_delete_only_draft(self):
        self.client.post(reverse('ledger:voucher_create'), self._post_data())
        v = Voucher.objects.get()
        self.client.post(reverse('ledger:voucher_finalize', args=[v.pk]))
        self.client.post(reverse('ledger:voucher_delete', args=[v.pk]))
        self.assertTrue(Voucher.objects.filter(pk=v.pk).exists())
        # سند پیش‌نویس دوم حذف می‌شود
        self.client.post(reverse('ledger:voucher_create'), self._post_data())
        v2 = Voucher.objects.latest('pk')
        self.client.post(reverse('ledger:voucher_delete', args=[v2.pk]))
        self.assertFalse(Voucher.objects.filter(pk=v2.pk).exists())

    def test_reverse_creates_counter_voucher(self):
        self.client.post(reverse('ledger:voucher_create'), self._post_data())
        v = Voucher.objects.get()
        self.client.post(reverse('ledger:voucher_finalize', args=[v.pk]))
        r = self.client.post(reverse('ledger:voucher_reverse', args=[v.pk]))
        self.assertEqual(r.status_code, 302)
        new = Voucher.objects.exclude(pk=v.pk).get()
        self.assertEqual(new.reverses_id, v.pk)
        v.refresh_from_db()
        self.assertTrue(v.is_reversed)

    # ── پارامترهای آدرس ──────────────────────────────────────────
    def _many(self, n):
        Voucher.objects.bulk_create([
            Voucher(company=self.company, fiscal_year=self.fy,
                    date=date(2026, 4, 1), status=Voucher.Status.FINAL,
                    description='سند %d' % i, created_by=self.user)
            for i in range(n)
        ])

    def test_pagination_keeps_filters_and_company(self):
        """لینک صفحهٔ دوم باید فیلترها و ``?company=`` سوپریوزر را با خود ببرد.

        بدون این، «بعدی» کاربر را به فهرست بی‌فیلتر پرتاب می‌کند و فیلترِ
        انتخاب‌شده‌اش بی‌صدا گم می‌شود.
        """
        self._many(PAGE_SIZE + 2)
        r = self.client.get(reverse('ledger:voucher_list'),
                            {'fy': self.fy.pk, 'status': Voucher.Status.FINAL,
                             'company': self.company.pk})
        self.assertEqual(r.context['last_page'], 2)
        self.assertEqual(r.context['nav_qs'],
                         'fy=%d&status=final&company=%d' % (self.fy.pk, self.company.pk))
        # در HTML، ``&`` جداکنندهٔ پارامترها escape می‌شود
        self.assertIn('status=final&amp;company=%d&amp;page=2' % self.company.pk,
                      r.content.decode())

    def test_pagination_without_filters_has_bare_page_link(self):
        self._many(PAGE_SIZE + 1)
        r = self.client.get(reverse('ledger:voucher_list'))
        self.assertEqual(r.context['nav_qs'], '')
        self.assertIn('page=2"', r.content.decode())

    def test_filter_form_carries_company_param(self):
        """فرم فیلتر، شرکتِ انتخابی سوپریوزر را در ثبت‌بعدی نگه می‌دارد."""
        other = Company.objects.create(name='شرکت ب')
        r = self.client.get(reverse('ledger:voucher_list'), {'company': other.pk})
        self.assertContains(r, 'name="company" value="%d"' % other.pk)
        r2 = self.client.get(reverse('ledger:voucher_list'),
                             {'company': other.pk, 'status': Voucher.Status.DRAFT})
        self.assertEqual(r2.context['company'].pk, other.pk)
        self.assertEqual(r2.context['status'], 'draft')

    def test_reverse_draft_blocked(self):
        self.client.post(reverse('ledger:voucher_create'), self._post_data())
        v = Voucher.objects.get()
        self.client.post(reverse('ledger:voucher_reverse', args=[v.pk]))
        self.assertEqual(Voucher.objects.count(), 1)  # سندی ساخته نشد
