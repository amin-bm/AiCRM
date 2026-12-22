# -*- coding: utf-8 -*-
"""تستِ «گیتِ تنظیمات حسابداری»: کدام حساب کجا الزامی است و پیامش به کجا اشاره می‌کند.

سه باگِ جدا که تا حالا هیچ تستی نداشتند و اینجا قفل می‌شوند:

۱) ``trading.services._settings`` «کامل بودنِ تنظیمات» را برابرِ ``ar`` +
   ``sales`` می‌گرفت و همان را بر **همهٔ** مسیرها می‌بست. شرکتی که فقط
   حساب‌های سمت خرید را تنظیم کرده بود، با پیام «تنظیمات حسابداری شرکت کامل
   نیست» از ثبت خرید هم محروم می‌شد. به‌علاوه ترفند ``Party.default_account``
   در ``_accounts`` عملاً کد مرده بود: گیت قبل از آن رد می‌شد.
۲) ``_settings`` تنظیمات را از رابطهٔ معکوسِ *کش‌شدهٔ* ``company.ledger_setting``
   می‌خواند و ``save_setting`` آن کش را پاک نمی‌کند؛ نمونهٔ قدیمیِ ``company``
   بعد از تنظیم‌شدن، ردیفِ کهنه را می‌دید و سند با حسابِ قدیمی نوشته می‌شد.
۳) پیامِ کمبود، کاربر را به ``init_company_ledger`` ارجاع می‌داد — دستورِ
   ترمینالی که کاربر عادی به آن دسترسی ندارد.

قاعده‌ای که این تست‌ها نگه می‌دارند: **هر مسیر فقط حساب‌هایی را می‌خواهد که
واقعاً در سند خودش مصرف می‌شود**، و هر پیام، فیلدِ خاص را نام می‌برد و راهِ
پرکردنش را از پنل نشان می‌دهد.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import CompanyMember
from companies.models import Company
from inventory.models import (Product, Warehouse, WarehouseStaff)
from ledger.models import Account, LedgerSetting, Party
from ledger.services.company_settings import (PANEL_SETTINGS_HINT,
                                              SETTINGS_ROW_HINT, get_setting,
                                              save_setting)
from ledger.services.fiscal import create_fiscal_year

from . import services_purchases as sp
from . import services_sales as ss
from .models import Invoice, PurchaseInvoice

D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی ۱۴۰۴

# (نامیدان، کد، نوع، ماهیت) — به‌ترتیب، ولی ساختشان در ``setUp`` ساده‌تر است.
ACCOUNTS = (
    ('ar_account', '1101', Account.Type.ASSET, Account.Nature.DEBIT),
    ('ap_account', '2101', Account.Type.LIABILITY, Account.Nature.CREDIT),
    ('sales_account', '5001', Account.Type.INCOME, Account.Nature.CREDIT),
    ('purchase_account', '5101', Account.Type.EXPENSE, Account.Nature.DEBIT),
    ('inventory_account', '1201', Account.Type.ASSET, Account.Nature.DEBIT),
    ('cogs_account', '5102', Account.Type.EXPENSE, Account.Nature.DEBIT),
    ('vat_output_account', '2102', Account.Type.LIABILITY, Account.Nature.CREDIT),
    ('vat_input_account', '1202', Account.Type.ASSET, Account.Nature.DEBIT),
)


class SettingsGateTests(TestCase):
    """زیرساخت: شرکت + کارتبل + سال مالی؛ تنظیمات را هر تست خودش می‌سازد."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='acct1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.acc = {}
        for name, code, type_, nature in ACCOUNTS:
            self.acc[name] = Account.objects.create(
                company=self.company, code=code, name=f'حساب {code}',
                type=type_, nature=nature)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.supplier = Party.objects.create(company=self.company, name='فروشنده')
        self.customer = Party.objects.create(company=self.company, name='مشتری')
        self.wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی', is_main=True)
        self.product = Product.objects.create(company=self.company, sku='P1',
                                              name='کالا الف', purchase_price=D('100'))
        CompanyMember.objects.create(user=self.user, company=self.company, status='active')
        staff = WarehouseStaff.objects.create(user=self.user, company=self.company,
                                              is_active=True)
        staff.warehouses.set([self.wh])

    # ---------------------------------------------------------------- ابزار
    def setting(self, **fields):
        """ردیف تنظیمات با هر مقدارِ داده‌شده؛ بقیهٔ نامیدان‌ها تهی می‌مانند.

        ``update_or_create`` و نه ``create``: بعضی تست‌ها اول با ``stock()``
        ردیف می‌سازند و بعد حساب‌های سمت فروش را اضافه می‌کنند. ``create`` دوم
        به ``IntegrityError`` روی یکتاییِ ``company_id`` می‌خورد — خطای زیرساختِ
        تست که پیامِ واقعیِ محصول را پنهان می‌کند.
        """
        obj, _ = LedgerSetting.objects.update_or_create(
            company=self.company, defaults=fields)
        return obj

    def buy(self, **kw):
        kw.setdefault('date', D1)
        kw.setdefault('supplier', self.supplier)
        kw.setdefault('warehouse', self.wh)
        kw.setdefault('lines', [{'product': self.product, 'qty': D('10'),
                                 'unit_price': D('500'), 'discount': D('0'),
                                 'description': 'کالا الف'}])
        return sp.register_purchase(self.company, self.user, **kw)

    def sell(self, **kw):
        kw.setdefault('date', D1)
        kw.setdefault('customer', self.customer)
        kw.setdefault('warehouse', self.wh)
        kw.setdefault('lines', [{'product': self.product, 'qty': D('2'),
                                 'unit_price': D('900'), 'discount': D('0'),
                                 'description': 'کالا الف'}])
        return ss.issue_sale(self.company, self.user, **kw)

    def stock(self):
        """موجودی می‌سازد تا تست‌های فروش به انبارِ خالی نخورند."""
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'],
                     purchase_account=self.acc['purchase_account'])
        self.buy()

    def assert_panel_hint(self, messages):
        """پیام‌ها باید پنل را نشان بدهند، نه دستورِ ترمینالِ بی‌دسترسی."""
        for text in messages:
            self.assertIn(PANEL_SETTINGS_HINT, text)
            self.assertNotIn('init_company_ledger', text)


# --------------------------------------------------------------------------- #
#  ۱) گیتِ سراسریِ ar+sales نبود
# --------------------------------------------------------------------------- #
class PurchaseSideGateTests(SettingsGateTests):
    def test_purchase_works_without_sales_side_accounts(self):
        """با ``ar``/``sales`` خالی، خرید باید ثبت شود — باگِ اصلی همین بود."""
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'],
                     purchase_account=self.acc['purchase_account'])
        doc = self.buy()
        self.assertEqual(doc.status, PurchaseInvoice.Status.REGISTERED)
        self.assertTrue(doc.voucher_id)

    def test_service_purchase_requires_purchase_account(self):
        """خریدِ *بدون انبار* (سطحِ خدمت) حسابِ ``purchase_account`` را می‌خواهد.

        با انبار، حسابِ کالا از ``inventory_account`` می‌آید و خالی‌بودنِ
        ``purchase_account`` مشروع است — پس این مسیر باید ``warehouse=None``
        باشد وگرنه چیزی جز «حسابِ مصرف‌نشده» را آزمایش نمی‌کند.
        """
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'])
        with self.assertRaises(ValidationError) as ctx:
            self.buy(warehouse=None)
        self.assertIn('purchase_account', ctx.exception.message_dict)
        self.assert_panel_hint(ctx.exception.messages)

    def test_empty_purchase_account_is_fine_when_warehouse_is_set(self):
        """``purchase_account`` خالی + انبار تعیین‌شده ⇒ خرید رد *نمی‌شود*."""
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'])
        doc = self.buy()
        self.assertEqual(doc.voucher.lines.filter(
            account=self.acc['inventory_account']).count(), 1)

    def test_supplier_default_account_rescues_missing_global_ap(self):
        """``Party.default_account`` حالا واقعاً اجرا می‌شود (قبلاً کد مرده بود)."""
        self.supplier.default_account = self.acc['ap_account']
        self.supplier.save(update_fields=['default_account'])
        self.setting(inventory_account=self.acc['inventory_account'],
                     purchase_account=self.acc['purchase_account'])
        doc = self.buy()
        self.assertEqual(doc.voucher.lines.filter(account=self.acc['ap_account']).count(), 1)

    def test_vat_input_only_required_when_vat_applies(self):
        """بدون مالیات، ``vat_input_account`` لازم نیست؛ با مالیات، بله."""
        base = dict(ap_account=self.acc['ap_account'],
                    inventory_account=self.acc['inventory_account'],
                    purchase_account=self.acc['purchase_account'])
        self.setting(**base)
        self.buy(vat_rate=D('0'))  # بدون مالیات باید رد شود
        with self.assertRaises(ValidationError) as ctx:
            self.buy(vat_rate=D('9'))
        self.assertIn('vat_input_account', ctx.exception.message_dict)


class SaleSideGateTests(SettingsGateTests):
    def test_sale_names_the_missing_account(self):
        """کمبودِ حساب فروش باید *همان فیلد* را نام ببرد، نه پیامِ سراسری."""
        self.setting(ar_account=self.acc['ar_account'],
                     inventory_account=self.acc['inventory_account'],
                     cogs_account=self.acc['cogs_account'])
        with self.assertRaises(ValidationError) as ctx:
            self.sell()
        self.assertIn('sales_account', ctx.exception.message_dict)
        self.assert_panel_hint(ctx.exception.messages)

    def test_all_missing_sale_accounts_reported_at_once(self):
        """همهٔ کم‌بودها یک‌جا؛ کاربر نباید چهار بار برگردد."""
        self.setting(ar_account=self.acc['ar_account'])
        with self.assertRaises(ValidationError) as ctx:
            self.sell()
        self.assertEqual(set(ctx.exception.message_dict),
                         {'sales_account', 'inventory_account', 'cogs_account'})

    def test_customer_default_account_rescues_missing_global_ar(self):
        """``customer.default_account`` جای ``ar_account`` سراسری را می‌گیرد."""
        self.customer.default_account = self.acc['ar_account']
        self.customer.save(update_fields=['default_account'])
        self.stock()
        self.setting(sales_account=self.acc['sales_account'],
                     inventory_account=self.acc['inventory_account'],
                     cogs_account=self.acc['cogs_account'])
        doc = self.sell()
        self.assertEqual(doc.status, Invoice.Status.ISSUED)
        self.assertEqual(doc.ar_account, self.acc['ar_account'])

    def test_vat_output_only_required_when_vat_applies(self):
        self.stock()
        self.setting(ar_account=self.acc['ar_account'],
                     sales_account=self.acc['sales_account'],
                     inventory_account=self.acc['inventory_account'],
                     cogs_account=self.acc['cogs_account'])
        self.sell(vat_rate=D('0'))  # بدون مالیات، حساب مالیات خروجی لازم نیست
        with self.assertRaises(ValidationError) as ctx:
            self.sell(vat_rate=D('9'))
        self.assertIn('vat_output_account', ctx.exception.message_dict)

    def test_service_level_sale_needs_no_sales_side_accounts(self):
        """``trading.services.issue_invoice`` هم نباید خرید/انبار بخواهد."""
        from . import services as ts
        self.setting(ar_account=self.acc['ar_account'],
                     sales_account=self.acc['sales_account'])
        inv = ts.issue_invoice(self.company, self.user, customer=self.customer,
                               date=D1, vat_rate=D('0'),
                               lines=[{'description': 'خدمات', 'qty': D('1'),
                                       'unit_price': D('1000'), 'discount': D('0')}])
        self.assertEqual(inv.voucher.lines.filter(account=self.acc['sales_account']).count(), 1)

    def test_service_level_sale_still_checks_ar_and_sales(self):
        """حذفِ گیت سراسری، الزامِ *این مسیر* را حذف نکرد."""
        from . import services as ts
        self.setting()  # ردیف هست، هیچ حسابی نیست
        with self.assertRaises(ValidationError) as ctx:
            ts.issue_invoice(self.company, self.user, customer=self.customer, date=D1,
                             lines=[{'description': 'خدمات', 'qty': D('1'),
                                     'unit_price': D('1000'), 'discount': D('0')}])
        self.assertIn('ar_account', ctx.exception.message_dict)
        self.assertIn('sales_account', ctx.exception.message_dict)


# --------------------------------------------------------------------------- #
#  ۲) خواندنِ تازهٔ تنظیمات (کش نبود)
# --------------------------------------------------------------------------- #
class FreshSettingsTests(SettingsGateTests):
    def test_settings_saved_after_company_was_loaded_are_seen(self):
        """``company`` نمونهٔ کهنه، بعد از ``save_setting`` حساب‌ها را می‌بیند.

        رابطهٔ یک‌به‌یکِ معکوس روی نمونه کش می‌شود و ``save_setting`` آن را پاک
        نمی‌کند؛ ``_settings`` باید مستقیم بپرسد وگرنه سند با تنظیماتِ کهنه
        نوشته می‌شود.
        """
        company = Company.objects.get(pk=self.company.pk)  # نمونهٔ جدا و بی‌تنظیمات
        # دسترسی مستقیم به رابطه استثنا می‌دهد، نه ``None`` برمی‌گرداند؛ پس
        # ``_settings`` که ``get_setting`` را صدا می‌زند به آن برنمی‌خورد.
        self.assertFalse(hasattr(company, 'ledger_setting'))

        save_setting(company, self.user, accounts={
            'ap_account': self.acc['ap_account'].pk,
            'inventory_account': self.acc['inventory_account'].pk,
            'purchase_account': self.acc['purchase_account'].pk})

        # ردیف هست و مسیرِ درست آن را می‌بیند: SELECT مستقیم، بدون تکیه بر
        # رابطهٔ کش‌شده. (در این نسخهٔ دکمنگ «نیست‌بودن» کش نمی‌شود، ولی
        # «بودن» می‌شود — آن حالت در تستِ بعدی جدا سنجیده می‌شود.)
        self.assertIsNotNone(get_setting(company))  # مسیرِ درست: SELECT مستقیم

        doc = sp.register_purchase(company, self.user, supplier=self.supplier,
                                   date=D1, warehouse=self.wh,
                                   lines=[{'product': self.product, 'qty': D('5'),
                                           'unit_price': D('300'), 'discount': D('0'),
                                           'description': 'کالا الف'}])
        self.assertTrue(doc.voucher_id)
        self.assertEqual(doc.voucher.lines.filter(
            account=self.acc['ap_account']).count(), 1)

    def test_voucher_uses_the_account_set_last(self):
        """تغییر حساب در تنظیمات، سنبِ بعدی را عوض می‌کند (نه سنبِ کش‌شده)."""
        other = Account.objects.create(company=self.company, code='2199',
                                       name='پرداختنی موقت', type=Account.Type.LIABILITY,
                                       nature=Account.Nature.CREDIT)
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'],
                     purchase_account=self.acc['purchase_account'])
        first = self.buy()
        save_setting(self.company, self.user,
                     accounts={'ap_account': other.pk})
        second = self.buy()
        self.assertEqual(first.voucher.lines.filter(account=self.acc['ap_account']).count(), 1)
        self.assertEqual(second.voucher.lines.filter(account=other).count(), 1)

    def test_service_ignores_the_stale_cached_relation(self):
        """کِشِ رابطهٔ معکوس، سند را با حساب *قدیمی* نمی‌نویسد.

        اینجا کش واقعاً پر است: ``company.ledger_setting`` یک‌بار خوانده شده و
        همان نمونه در ``_state.fields_cache`` نشسته. بعد ``save_setting`` ردیف را
        با حساب تازه عوض می‌کند — ولی از نمونهٔ *دیگری*، پس کش این نمونه
        دست‌نخورده می‌ماند. ``_settings`` باید SELECT مستقیم بزند و ``other`` را
        بیاورد؛ اگر به ``company.ledger_setting`` تکیه کند، حساب کهنه در سند
        می‌نشیند.
        """
        self.setting(ap_account=self.acc['ap_account'],
                     inventory_account=self.acc['inventory_account'],
                     purchase_account=self.acc['purchase_account'])

        company = Company.objects.get(pk=self.company.pk)
        first = company.ledger_setting           # ← همین‌جا کش پر می‌شود
        self.assertEqual(first.ap_account_id, self.acc['ap_account'].pk)

        other = Account.objects.create(company=self.company, code='2299',
                                       name='پرداختنی موقت ب',
                                       type=Account.Type.LIABILITY,
                                       nature=Account.Nature.CREDIT)
        save_setting(company, self.user, accounts={'ap_account': other.pk})

        # کشِ همان نمونه هنوز قدیمی است — این واقعیتِ دکمنگ است، نه باگ.
        self.assertEqual(company.ledger_setting.ap_account_id,
                         self.acc['ap_account'].pk)
        # ولی مسیرِ سرویس قدیمی را نمی‌بیند.
        self.assertEqual(get_setting(company).ap_account_id, other.pk)

        doc = sp.register_purchase(company, self.user, supplier=self.supplier,
                                   date=D1, warehouse=self.wh,
                                   lines=[{'product': self.product, 'qty': D('2'),
                                           'unit_price': D('150'), 'discount': D('0'),
                                           'description': 'کالا الف'}])
        self.assertEqual(doc.voucher.lines.filter(account=other).count(), 1)
        self.assertEqual(doc.voucher.lines.filter(
            account=self.acc['ap_account']).count(), 0)


# --------------------------------------------------------------------------- #
#  ۳) ردیفِ تنظیماتِ پیدا نشد + جنس پیام
# --------------------------------------------------------------------------- #
class MissingSettingsRowTests(SettingsGateTests):
    def test_missing_row_is_keyed_and_points_to_the_panel(self):
        """بدون ردیفِ تنظیمات: کلیدِ ``settings`` + راهنمای پنل (نه ترمینال)."""
        with self.assertRaises(ValidationError) as ctx:
            self.buy()
        self.assertIn('settings', ctx.exception.message_dict)
        self.assertIn(SETTINGS_ROW_HINT, ctx.exception.message_dict['settings'])
        self.assertNotIn('init_company_ledger', ''.join(ctx.exception.messages))

    def test_error_carries_message_dict_not_bare_text(self):
        """``ValidationError`` با پیامِ آزاد، ``message_dict`` خالی می‌دهد."""
        with self.assertRaises(ValidationError) as ctx:
            self.sell()
        self.assertTrue(ctx.exception.message_dict)
