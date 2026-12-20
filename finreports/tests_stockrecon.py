# -*- coding: utf-8 -*-
"""تست مغایرت‌گیری ماندهٔ انبار ↔ دفتر (فاز M6).

قراردادهایی که قفل می‌شوند:
1. موجودیِ بدونِ تنظیم‌شدنِ حساب ← در سطل «بدون حساب» و گزارشِ خراب.
2. هر تراکنشی که سند FINAL داشته ← مغایرت صفر (balanced).
3. تراکنش بی‌سند ← اختلاف توضیح‌دار (unposted) ولی «بی‌دلیل» نیست.
4. سندِ اشتباه/پیش‌نویس ← اختلاف بی‌دلیل (unexplained) که باید دستی بررسی شود.
5. خروجِ بی‌سند ← ماندهٔ دفتر بالاتر از انبار (اختلاف منفی).
6. انتساب کالا به حسابِ اختصاصی خودش + جداسازی کامل شرکت‌ها.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role

from inventory.models import (InventorySetting, Product, StockBalance,
    StockMovement, Warehouse)
from inventory.services.stock import apply_movement, get_settings
from inventory.tests import InventoryTestMixin
from ledger.models import Account, AccountRole, MemberAccess, Voucher
from ledger.services.vouchers import create_voucher, finalize_voucher

from .services.stockrecon import reconcile

D = Decimal
D1 = date(2026, 6, 1)
ZERO = D('0')


class StockReconTests(InventoryTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.settings = get_settings(self.company)
        self.settings.inventory_account = self.inv_acc
        self.settings.cogs_account = self.cogs
        self.settings.purchase_account = self.payable
        self.settings.save()

    # ── ابزار ──────────────────────────────────────────────────────────
    def _in(self, qty=10, cost=1000, product=None, warehouse=None):
        return apply_movement(self.company, self.user,
                              warehouse=warehouse or self.wh,
                              product=product or self.product,
                              movement_type=StockMovement.Kind.PURCHASE_IN,
                              qty=D(str(qty)), unit_cost=D(str(cost)), date=D1)

    def _out(self, qty=4, product=None, warehouse=None):
        return apply_movement(self.company, self.user,
                              warehouse=warehouse or self.wh,
                              product=product or self.product,
                              movement_type=StockMovement.Kind.SALES_OUT,
                              qty=D(str(qty)), date=D1)

    def _voucher(self, lines, status='final'):
        v = create_voucher(self.company, self.user, fiscal_year=self.fy, date=D1,
                           voucher_type=Voucher.Type.GENERAL,
                           description='تست مغایرت‌گیری', lines=lines)
        return finalize_voucher(v, self.user) if status == 'final' else v

    def _post(self, amount, debit=None, credit=None, movements=(), status='final'):
        """سندِ موجودی‌کالا/پرداختنی و پیوند اختیاری آن به تراکنش‌ها."""
        debit = debit or self.inv_acc
        credit = credit or self.payable
        v = self._voucher([{'account': debit, 'debit': D(str(amount)), 'credit': ZERO},
                           {'account': credit, 'debit': ZERO, 'credit': D(str(amount))}],
                          status=status)
        for m in movements:
            m.voucher = v
            m.save(update_fields=['voucher'])
        return v

    def _row(self, company, account=None, **kw):
        data = reconcile(company, **kw)
        if account is None:
            return data['totals']
        for row in data['accounts']:
            if (row['account'] is not None and row['account'].pk == account.pk):
                return row
        self.fail(f'ردیف حساب {account.code} در گزارش نیست')

    # ── ۱) نبودِ حساب ─────────────────────────────────────────────────
    def test_missing_inventory_account_goes_to_unassigned_bucket(self):
        self.settings.inventory_account = None
        self.settings.save()
        self._in(10, 1000)
        totals = self._row(self.company)
        self.assertEqual(totals['stock'], D('10000'))
        self.assertEqual(totals['unassigned'], D('10000'))
        self.assertEqual(totals['ledger'], ZERO)
        self.assertFalse(totals['balanced'])

    def test_unassigned_row_is_reported_without_an_account(self):
        self.settings.inventory_account = None
        self.settings.save()
        self._in(3, 500)
        rows = reconcile(self.company)['accounts']
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['account'])
        self.assertEqual(rows[0]['stock_value'], D('1500'))

    # ── ۲) حالت متعادل ────────────────────────────────────────────────
    def test_balanced_when_every_movement_has_a_final_voucher(self):
        mv = self._in(10, 1000)
        self._post(10000, movements=[mv])
        totals = self._row(self.company)
        self.assertEqual(totals['stock'], D('10000'))
        self.assertEqual(totals['ledger'], D('10000'))
        self.assertEqual(totals['gap'], ZERO)
        self.assertEqual(totals['unposted'], ZERO)
        self.assertEqual(totals['unexplained'], ZERO)
        self.assertTrue(totals['balanced'])

    def test_posted_amount_matches_fifo_cost(self):
        self._in(10, 1000)
        self._post(10000)
        self.assertEqual(self._row(self.company, self.inv_acc)['stock_value'], D('10000'))

    # ── ۳) توضیح اختلاف با تراکنش بی‌سند ──────────────────────────────
    def test_unposted_movements_explain_the_gap(self):
        self._in(10, 1000)
        totals = self._row(self.company)
        self.assertEqual(totals['gap'], D('10000'))
        self.assertEqual(totals['unposted'], D('10000'))
        self.assertEqual(totals['unexplained'], ZERO)
        self.assertFalse(totals['balanced'])

    def test_outbound_without_voucher_makes_ledger_higher(self):
        mv = self._in(10, 1000)
        self._post(10000, movements=[mv])
        self._out(4)
        totals = self._row(self.company)
        self.assertEqual(totals['stock'], D('6000'))
        self.assertEqual(totals['ledger'], D('10000'))
        self.assertEqual(totals['gap'], D('-4000'))
        self.assertEqual(totals['unposted'], D('-4000'))
        self.assertEqual(totals['unexplained'], ZERO)

    def test_unposted_counts_and_value_are_exposed_per_row(self):
        mv = self._in(10, 1000)
        self._post(10000, movements=[mv])
        self._out(2)
        self._out(1)
        row = self._row(self.company, self.inv_acc)
        self.assertEqual(row['unposted_count'], 2)
        self.assertEqual(row['unposted'], D('-3000'))
        self.assertEqual(row['movements'], 3)

    # ── ۴) اختلاف بی‌دلیل ─────────────────────────────────────────────
    def test_wrong_posted_amount_is_unexplained(self):
        mv = self._in(10, 1000)
        self._post(8000, movements=[mv])   # سندِ ۲۰۰۰ تومان کم‌تر از ارزش انبار
        row = self._row(self.company, self.inv_acc)
        self.assertEqual(row['gap'], D('2000'))
        self.assertEqual(row['unposted'], ZERO)
        self.assertEqual(row['unexplained'], D('2000'))

    def test_draft_voucher_does_not_count_as_ledger_balance(self):
        mv = self._in(10, 1000)
        self._post(10000, movements=[mv], status='draft')
        row = self._row(self.company, self.inv_acc)
        self.assertEqual(row['ledger_balance'], ZERO)
        self.assertEqual(row['unposted'], ZERO)      # تراکنش سند دارد
        self.assertEqual(row['unexplained'], D('10000'))  # ولی سند FINAL نیست

    def test_other_company_voucher_does_not_change_balance(self):
        self._in(10, 1000)
        self._acc(self.other, '1203', 'موجودی کالای شرکت دیگر',
                  Account.Type.ASSET, Account.Nature.DEBIT)
        self._row(self.company, self.inv_acc)  # فقط شرکت خودی نگاه می‌شود
        totals = self._row(self.company)
        self.assertEqual(totals['ledger'], ZERO)

    # ── ۵) چند حساب ───────────────────────────────────────────────────
    def test_product_specific_account_is_used_for_attribution(self):
        other_acc = self._acc(self.company, '1204', 'موجودی کالای جانبی',
                              Account.Type.ASSET, Account.Nature.DEBIT)
        p2 = Product.objects.create(company=self.company, sku='P-2', name='کالای جانبی',
                                    unit=self.unit, inventory_account=other_acc)
        self._in(10, 1000)                       # → حساب ۱۲۰۳ (تنظیم شرکت)
        self._in(5, 500, product=p2)             # → حساب ۱۲۰۴ (اختصاصی کالا)
        self.assertEqual(self._row(self.company, self.inv_acc)['stock_value'], D('10000'))
        self.assertEqual(self._row(self.company, other_acc)['stock_value'], D('2500'))
        totals = self._row(self.company)
        self.assertEqual(totals['stock'], D('12500'))
        self.assertEqual(totals['gap'], D('12500'))

    def test_empty_accounts_only_with_include_empty(self):
        empty_acc = self._acc(self.company, '1209', 'موجودی کالای امانی',
                              Account.Type.ASSET, Account.Nature.DEBIT)
        self.wh.account = empty_acc   # «حساب خاص انبار» ← عضو کدینگِ هدف
        self.wh.save(update_fields=['account'])
        self._in(1, 100)
        self.assertIn(empty_acc.pk, [r['account'].pk if r['account'] else None
                                     for r in reconcile(self.company)['accounts']])
        slim = [r for r in reconcile(self.company, include_empty=False)['accounts']
                if r['stock_value'] or r['ledger'] or r['unposted_effect']]
        self.assertNotIn(empty_acc.pk, [r['account'].pk for r in slim])

    # ── ۶) تفکیک انبار/کالا و جداسازی شرکت ────────────────────────────
    def test_warehouse_rows_sum_to_stock_total(self):
        self._in(10, 1000, warehouse=self.wh)
        self._in(4, 1000, warehouse=self.wh2)
        data = reconcile(self.company)
        self.assertEqual(sum((w['value'] for w in data['warehouses']), ZERO),
                         data['totals']['stock'])
        self.assertEqual(sum(w['unposted_count'] for w in data['warehouses']), 2)

    def test_by_product_lists_products_with_unposted_movements(self):
        self._in(10, 1000)
        rows = reconcile(self.company)['by_product']
        self.assertEqual([r['product_id'] for r in rows], [self.product.pk])
        self.assertEqual(rows[0]['unposted'], D('10000'))
        self.assertEqual(rows[0]['stock_value'], D('10000'))

    def test_service_is_read_only(self):
        mv = self._in(10, 1000)
        reconcile(self.company)
        reconcile(self.company, include_empty=False)
        mv.refresh_from_db()
        self.assertIsNone(mv.voucher)
        self.assertEqual(StockBalance.objects.filter(company=self.company).count(), 1)

    # ── ۷) پنهان‌سازی پول ─────────────────────────────────────────────
    def test_show_value_false_blanks_money_but_keeps_structure(self):
        self._in(10, 1000)
        data = reconcile(self.company, show_value=False)
        row = data['accounts'][0]
        self.assertIsNone(row['stock_value'])
        self.assertIsNone(row['ledger_balance'])
        self.assertIsNone(row['gap'])
        self.assertIsNone(data['totals']['stock'])
        self.assertEqual(row['unposted_count'], 1)   # شمارش، پول نیست


class StockReconViewTests(InventoryTestMixin, TestCase):
    """قراردادهای لایهٔ ویو: دروازهٔ مجوز، پنهان‌ماندن پول سمت سرور، فیلتر خالی‌ها.

    سناریوی ثابت: ۱۰ عدد ورود به قیمت ۱۰۰۰ (۱۰٬۰۰۰) و ۴ عدد خروج بی‌سند
    (۴٬۰۰۰) ← ماندهٔ انبار ۶٬۰۰۰ و ماندهٔ دفتر صفر، یعنی اختلاف ۶٬۰۰۰ که
    همهٔ آن با تراکنش‌های بی‌سند توضیح داده می‌شود (بی‌دلیل = صفر).
    """

    def setUp(self):
        super().setUp()
        settings = get_settings(self.company)
        settings.inventory_account = self.inv_acc
        settings.cogs_account = self.cogs
        settings.purchase_account = self.payable
        settings.save()

        self.member = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        self.url = reverse('finreports:stock_recon')
        self.client.force_login(self.user)

        self.inbound(10, 1000)     # ۱۰٬۰۰۰ ورودِ بی‌سند
        self.outbound(4)           # ۴٬۰۰۰ خروجِ بی‌سند

    def _grant(self, *perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش تست', permissions=list(perms))
        MemberAccess.objects.create(member=self.member, role=role)

    # ── دسترسی ─────────────────────────────────────────────────────────
    def test_anonymous_is_redirected_to_login(self):
        self.client.logout()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_without_report_view_is_forbidden(self):
        """عضوِ شرکت ولی بدون نقش: دروازه باید ببندد، نه اینکه خالی رندر کند."""
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 403)

    def test_page_renders_gap_and_its_explanation(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['show_value'])
        t = r.context['recon']['totals']
        self.assertEqual(t['stock'], D('6000'))
        self.assertEqual(t['ledger'], ZERO)
        self.assertEqual(t['gap'], D('6000'))
        self.assertEqual(t['unposted'], D('6000'))
        self.assertEqual(t['unexplained'], ZERO)
        self.assertEqual(t['unposted_count'], 2)
        self.assertEqual(t['movements'], 2)      # هر دو تراکنش روی حساب ۱۲۰۳
        self.assertFalse(t['balanced'])

    # ── پول ────────────────────────────────────────────────────────────
    def test_without_stock_value_money_is_dropped_server_side(self):
        self._grant('report.view')
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['show_value'])
        recon = r.context['recon']
        self.assertFalse(recon['money_visible'])
        self.assertIsNone(recon['totals']['stock'])
        self.assertIsNone(recon['accounts'][0]['stock_value'])
        self.assertEqual(recon['accounts'][0]['unposted_count'], 2)  # شمارش می‌ماند
        page = r.content.decode()
        self.assertNotIn('ماندهٔ انبار</th>', page)   # ستونِ پولی اصلاً رندر نمی‌شود
        self.assertIn('پنهان', page)
        # کارتِ «وضعیت» هم پول را پنهان می‌کند؛ ``totals.unexplained`` در این
        # حالت ``None`` است و اگر پشتِ شرط نرود، رشتهٔ «None» خام در صفحه
        # می‌نشیند («و None باقی می‌ماند»). پس هیچ «None»ی در پاسخ نباشد.
        self.assertNotIn('None', page)
        self.assertIn('تراکنشِ بی‌سند ثبت شده است', page)

    def test_with_stock_value_money_columns_are_rendered(self):
        self._grant('report.view', 'stock.value')
        page = self.client.get(self.url).content.decode()
        self.assertIn('ماندهٔ انبار</th>', page)
        self.assertIn('6000', page)

    # ── فیلترها و جداسازی شرکت ─────────────────────────────────────────
    def test_empty_filter_hides_accounts_with_nothing(self):
        """حسابِ «خاص انبار» که هیچ مانده‌ای ندارد، فقط با ``?empty=0`` می‌رود."""
        self.wh.account = self.cogs
        self.wh.save(update_fields=['account'])
        self._grant('report.view')
        rows = self.client.get(self.url).context['recon']['accounts']
        tight = self.client.get(self.url, {'empty': '0'}).context['recon']['accounts']
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(tight), 1)
        self.assertEqual(tight[0]['account'].pk, self.inv_acc.pk)

    def test_other_company_stock_leaks_nowhere(self):
        StockBalance.objects.create(company=self.other, warehouse=self.other_wh,
                                    product=self.other_product,
                                    qty=D('99'), avg_cost=D('7000'),
                                    value=D('693000'))
        self._grant('report.view', 'stock.value')
        r = self.client.get(self.url)
        self.assertEqual(r.context['recon']['totals']['stock'], D('6000'))
        self.assertNotIn('693000', r.content.decode())
