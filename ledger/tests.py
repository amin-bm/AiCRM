# -*- coding: utf-8 -*-
"""تست‌های ماژول حسابداری (ledger).

پوشش: جداسازی شرکت‌ها، اعتبارسنجی سند، چرخهٔ عمر سند، تراز آزمایشی،
بستن/بازکردن دوره، سند برگشت، انتقال مانده، تاریخچهٔ فقط‌افزودنی و
دستور init_company_ledger.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import TestCase

from companies.models import Company

from .models import (
    Account, AuditLog, AuditLogImmutableError, CostCenter, FiscalYear,
    LedgerSetting, Party, PartyRole, Voucher, VoucherLine,
)
from .services.fiscal import (
    close_fiscal_year, create_fiscal_year, open_with_carryforward,
    reopen_fiscal_year,
)
from .services.vouchers import (
    create_voucher, delete_voucher, finalize_voucher, reverse_voucher,
    trial_balance, update_voucher,
)

D = Decimal


class LedgerTestMixin:
    """زیرساخت مشترک: دو شرکت، حساب‌های پایه و یک سال مالی فعال."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='acc1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.bank = self._acc('1101', 'بانک', Account.Type.ASSET, Account.Nature.DEBIT)
        self.cash = self._acc('1102', 'صندوق', Account.Type.ASSET, Account.Nature.DEBIT)
        self.ar = self._acc('1201', 'حساب‌های دریافتنی', Account.Type.ASSET, Account.Nature.DEBIT,
                            party_linkable=True)
        self.ap = self._acc('2101', 'حساب‌های پرداختنی', Account.Type.LIABILITY, Account.Nature.CREDIT)
        self.capital = self._acc('3101', 'سرمایه', Account.Type.EQUITY, Account.Nature.CREDIT)
        self.retained = self._acc('3901', 'سود و زیان انباشته', Account.Type.EQUITY, Account.Nature.CREDIT)
        self.sales = self._acc('4101', 'فروش', Account.Type.INCOME, Account.Nature.CREDIT)
        self.expense = self._acc('5101', 'بهای تمام‌شده', Account.Type.EXPENSE, Account.Nature.DEBIT)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.other_fy = create_fiscal_year(self.other, self.user, '۱۴۰۴',
                                           date(2026, 3, 21), date(2027, 3, 20))

    def _acc(self, code, name, type_, nature, **kw):
        return Account.objects.create(company=self.company, code=code, name=name,
                                      type=type_, nature=nature, **kw)

    def other_acc(self, code, name, type_, nature):
        return Account.objects.create(company=self.other, code=code, name=name,
                                      type=type_, nature=nature)

    def lines(self, *pairs):
        """(*[(حساب, بدهکار, بستانکار), ...]) → لیست قلم‌ها"""
        return [{'account': a, 'debit': d, 'credit': c} for a, d, c in pairs]

    def make_voucher(self, pairs, company=None, fy=None, when=date(2026, 4, 1), **kw):
        return create_voucher(company or self.company, self.user, fiscal_year=fy or self.fy,
                              date=when, lines=self.lines(*pairs), **kw)


class VoucherValidationTests(LedgerTestMixin, TestCase):
    """کنترل‌های اعتبارسنجی قلم سند."""

    def test_single_line_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0)])

    def test_unbalanced_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('999'))])

    def test_both_sides_zero_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, 0, 0), (self.sales, 0, 0)])

    def test_third_decimal_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('10.555'), 0), (self.sales, 0, D('10.555'))])

    def test_negative_amount_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('-100'), 0), (self.sales, 0, D('-100'))])

    def test_both_sides_nonzero_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('100'), D('1')), (self.sales, 0, D('101'))])

    def test_duplicate_account_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('600'), 0), (self.bank, D('400'), 0),
                               (self.sales, 0, D('1000'))])

    def test_group_account_not_postable_rejected(self):
        group = Account.objects.create(company=self.company, code='1', name='دارایی‌ها',
                                       type=Account.Type.ASSET, nature=Account.Nature.DEBIT,
                                       is_postable=False)
        with self.assertRaises(ValidationError):
            self.make_voucher([(group, D('1000'), 0), (self.sales, 0, D('1000'))])

    def test_inactive_account_rejected(self):
        self.bank.is_active = False
        self.bank.save(update_fields=['is_active'])
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])

    def test_other_company_account_rejected(self):
        alien = self.other_acc('1199', 'بانک متعلق به شرکت دیگر',
                               Account.Type.ASSET, Account.Nature.DEBIT)
        with self.assertRaises(ValidationError):
            self.make_voucher([(alien, D('1000'), 0), (self.sales, 0, D('1000'))])

    def test_other_company_fiscal_year_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))],
                              fy=self.other_fy)

    def test_date_outside_fiscal_year_rejected(self):
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))],
                              when=date(2027, 4, 1))

    def test_draft_rejected_in_closed_year(self):
        FiscalYear.objects.filter(pk=self.fy.pk).update(is_closed=True)
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])


class VoucherLifecycleTests(LedgerTestMixin, TestCase):
    """پیش‌نویس ← نهایی، شماره‌گذاری، ویرایش/حذف و برگشت."""

    def test_draft_has_no_number_then_finalizes(self):
        v = self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self.assertIsNone(v.number)
        v = finalize_voucher(v, self.user)
        self.assertEqual(v.status, Voucher.Status.FINAL)
        self.assertEqual(v.number, 1)
        self.assertEqual(v.total_debit, D('1000'))
        self.assertEqual(v.total_credit, D('1000'))

    def test_edit_draft_allowed(self):
        v = self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        updated = update_voucher(v, self.user, lines=self.lines(
            (self.cash, D('1000'), 0), (self.sales, 0, D('1000'))))
        self.assertEqual([line.account_id for line in updated.lines.all()],
                         [self.cash.pk, self.sales.pk])

    def test_edit_final_rejected(self):
        v = finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        with self.assertRaises(ValidationError):
            update_voucher(v, self.user, lines=self.lines(
                (self.cash, D('1000'), 0), (self.sales, 0, D('1000'))))

    def test_delete_final_rejected_and_draft_deletable(self):
        draft = self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        final = finalize_voucher(self.make_voucher(
            [(self.cash, D('500'), 0), (self.sales, 0, D('500'))]), self.user)
        with self.assertRaises(ValidationError):
            delete_voucher(final, self.user)
        delete_voucher(draft, self.user)
        self.assertFalse(Voucher.objects.filter(pk=draft.pk).exists())
        self.assertTrue(Voucher.objects.filter(pk=final.pk).exists())

    def test_finalize_twice_rejected(self):
        v = finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        with self.assertRaises(ValidationError):
            finalize_voucher(v, self.user)

    def test_numbers_sequential_per_fiscal_year(self):
        for amount in (D('100'), D('200'), D('300')):
            finalize_voucher(self.make_voucher(
                [(self.bank, amount, 0), (self.sales, 0, amount)]), self.user)
        self.assertEqual(
            list(Voucher.objects.filter(company=self.company).order_by('number')
                 .values_list('number', flat=True)), [1, 2, 3])

    def test_reverse_final_voucher(self):
        v = finalize_voucher(self.make_voucher(
            [(self.ar, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        rev = reverse_voucher(v, self.user)
        self.assertEqual(rev.voucher_type, Voucher.Type.REVERSAL)
        self.assertEqual(rev.status, Voucher.Status.FINAL)
        self.assertEqual(rev.reverses_id, v.pk)
        rows = {r['code']: r for r in trial_balance(self.company, self.fy)}
        self.assertEqual(rows['1201']['balance'], D('0'))
        self.assertEqual(rows['4101']['balance'], D('0'))

    def test_reverse_twice_rejected(self):
        v = finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        reverse_voucher(v, self.user)
        with self.assertRaises(ValidationError):
            reverse_voucher(v, self.user)


class TrialBalanceTests(LedgerTestMixin, TestCase):
    """تراز آزمایشی از قلم‌های FINAL."""

    def test_balances_and_as_of(self):
        finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))], when=date(2026, 4, 1)),
            self.user)
        finalize_voucher(self.make_voucher(
            [(self.expense, D('250.50'), 0), (self.bank, 0, D('250.50'))], when=date(2026, 4, 10)),
            self.user)
        rows = {r['code']: r for r in trial_balance(self.company, self.fy)}
        self.assertEqual(rows['1101']['balance'], D('749.50'))
        self.assertEqual(rows['4101']['credit'], D('1000'))
        self.assertEqual(rows['5101']['debit'], D('250.50'))
        early = {r['code']: r for r in trial_balance(self.company, self.fy, as_of_date=date(2026, 4, 5))}
        self.assertEqual(early['1101']['balance'], D('1000'))
        self.assertNotIn('5101', early)

    def test_draft_vouchers_excluded(self):
        self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self.assertEqual(trial_balance(self.company, self.fy), [])

    def test_company_isolation(self):
        finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        self.assertEqual(trial_balance(self.other, self.other_fy), [])


class FiscalYearFlowTests(LedgerTestMixin, TestCase):
    """ایجاد/بستن/بازکردن دوره، سند اختتامیه و انتقال مانده."""

    def test_duplicate_year_name_rejected(self):
        with self.assertRaises(ValidationError):
            create_fiscal_year(self.company, self.user, '۱۴۰۴', date(2026, 3, 21), date(2027, 3, 20))

    def test_invalid_range_rejected(self):
        with self.assertRaises(ValidationError):
            create_fiscal_year(self.company, self.user, '۱۴۰۵', date(2027, 3, 21), date(2026, 3, 20))

    def _close_setup(self):
        LedgerSetting.objects.create(company=self.company, closing_account=self.retained)
        finalize_voucher(self.make_voucher(
            [(self.expense, D('500'), 0), (self.bank, 0, D('500'))]), self.user)
        finalize_voucher(self.make_voucher(
            [(self.bank, D('2000'), 0), (self.sales, 0, D('2000'))]), self.user)

    def test_close_writes_balanced_closing_voucher(self):
        self._close_setup()
        fy = close_fiscal_year(self.company, self.user, self.fy)
        self.assertTrue(fy.is_closed)
        closing = Voucher.objects.get(company=self.company, voucher_type=Voucher.Type.CLOSING)
        self.assertEqual(closing.status, Voucher.Status.FINAL)
        self.assertEqual(closing.total_debit, closing.total_credit)
        codes = {line.account.code: line for line in closing.lines.select_related('account')}
        self.assertEqual(codes['4101'].debit, D('2000'))   # بستن درآمد
        self.assertEqual(codes['5101'].credit, D('500'))   # بستن هزینه
        self.assertEqual(codes['3901'].credit, D('1500'))  # سود خالص به انباشته

    def test_close_without_closing_account_rejected(self):
        with self.assertRaises(ValidationError):
            close_fiscal_year(self.company, self.user, self.fy)

    def test_close_blocked_by_draft(self):
        self._close_setup()
        self.make_voucher([(self.cash, D('100'), 0), (self.expense, 0, D('100'))])
        with self.assertRaises(ValidationError):
            close_fiscal_year(self.company, self.user, self.fy)

    def test_no_voucher_after_close_and_reopen(self):
        self._close_setup()
        close_fiscal_year(self.company, self.user, self.fy)
        with self.assertRaises(ValidationError):
            self.make_voucher([(self.cash, D('100'), 0), (self.expense, 0, D('100'))])
        reopen_fiscal_year(self.company, self.user, self.fy)
        self.assertFalse(FiscalYear.objects.get(pk=self.fy.pk).is_closed)
        v = self.make_voucher([(self.cash, D('100'), 0), (self.expense, 0, D('100'))])
        self.assertEqual(v.status, Voucher.Status.DRAFT)

    def test_carryforward_moves_permanent_balances_only(self):
        self._close_setup()
        close_fiscal_year(self.company, self.user, self.fy)
        new_fy = open_with_carryforward(self.company, self.user, '۱۴۰۵',
                                        date(2027, 3, 21), date(2028, 3, 20))
        self.assertTrue(FiscalYear.objects.filter(pk=new_fy.pk, is_active=True).exists())
        self.assertFalse(FiscalYear.objects.get(pk=self.fy.pk).is_active)
        opening = Voucher.objects.get(company=self.company, voucher_type=Voucher.Type.OPENING)
        self.assertEqual(opening.status, Voucher.Status.FINAL)
        codes = {line.account.code: (line.debit, line.credit)
                 for line in opening.lines.select_related('account')}
        self.assertEqual(codes['1101'], (D('1500'), D('0')))   # مانده بانک
        self.assertEqual(codes['3901'], (D('0'), D('1500')))   # مانده انباشته
        self.assertNotIn('4101', codes)  # درآمد منتقل نمی‌شود
        self.assertNotIn('5101', codes)  # هزینه منتقل نمی‌شود
        self.assertEqual(opening.total_debit, opening.total_credit)

    def test_carryforward_requires_closed_year(self):
        with self.assertRaises(ValidationError):
            open_with_carryforward(self.company, self.user, '۱۴۰۵',
                                   date(2027, 3, 21), date(2028, 3, 20))


class AuditTrailTests(LedgerTestMixin, TestCase):
    """تاریخچهٔ عملیات: ثبت خودکار و فقط‌افزودنی بودن."""

    def test_operations_are_logged(self):
        v = finalize_voucher(self.make_voucher(
            [(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))]), self.user)
        actions = set(AuditLog.objects.filter(company=self.company)
                      .values_list('action', flat=True))
        self.assertIn('voucher.create', actions)
        self.assertIn('voucher.finalize', actions)
        self.assertIn('voucher', {a.split('.')[0] for a in actions})  # پیش‌وند ماژول

    def test_log_is_append_only(self):
        self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        qs = AuditLog.objects.filter(company=self.company)
        with self.assertRaises(AuditLogImmutableError):
            qs.update(new={})
        with self.assertRaises(AuditLogImmutableError):
            qs.delete()
        self.assertTrue(qs.exists())

    def test_log_isolated_per_company(self):
        self.make_voucher([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self.assertEqual(AuditLog.objects.filter(company=self.other, action__startswith='voucher.').count(), 0)


class InitCommandTests(LedgerTestMixin, TestCase):
    """دستور init_company_ledger: کاشت چارت، نقش‌ها و تنظیمات (idempotent)."""

    def test_seeds_chart_settings_and_roles(self):
        call_command('init_company_ledger', company=self.company.pk)
        self.assertTrue(self.company.accounts.filter(code='1101').exists())
        setting = self.company.ledger_setting
        self.assertEqual(setting.ar_account.code, '1201')
        self.assertEqual(setting.sales_account.code, '4101')
        self.assertEqual(setting.closing_account.code, '3901')
        self.assertEqual(PartyRole.objects.count(), 5)
        from .permissions import SYSTEM_ROLES
        self.assertEqual(len(SYSTEM_ROLES), 8)

    def test_idempotent(self):
        call_command('init_company_ledger', company=self.company.pk)
        before = self.company.accounts.count()
        call_command('init_company_ledger', company=self.company.pk)
        self.assertEqual(self.company.accounts.count(), before)
        self.assertEqual(PartyRole.objects.count(), 5)

    def test_missing_company_raises(self):
        with self.assertRaises(CommandError):
            call_command('init_company_ledger', company=999999)

    def test_all_flag(self):
        call_command('init_company_ledger', all=True)
        self.assertTrue(self.company.accounts.exists())
        self.assertTrue(self.other.accounts.exists())
