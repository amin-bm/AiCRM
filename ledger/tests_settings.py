# -*- coding: utf-8 -*-
"""تست‌های صفحهٔ «تنظیمات حسابداری شرکت» (``ledger/views_settings.py``).

سه ستونِ سنجش، به همان ترتیبِ اهمیت:

۱. **دروازه** — ``setting.view`` صفحه را باز می‌کند (با فرمِ غیرفعال)،
   ``setting.edit`` هم می‌تواند باز کند هم ذخیره، و بی‌مجوز هیچ‌کدام ۴۰۳
   می‌گیرد. «فقط ویرایش» هم باید بتواند صفحه را *باز* کند؛ دروازهٔ تک‌مجوزی
   این را خراب می‌کرد (رگرسیون: ``test_edit_only_member_can_open``).
۲. **قفل شرکت** — ``?company=`` فقط برای سوپریوزر معنا دارد و عددِ خرابش
   کرش نمی‌کند؛ لیستِ حساب‌های پیشنهادی هم هرگز حسابِ شرکت دیگر، گروه یا
   راکد را نشان نمی‌دهد (پیشنهادِ حسابی که ذخیره‌اش خطا بدهد یعنی UI دروغ
   می‌گوید).
۳. **نوشتنِ قابل‌اتکا** — اعتبارسنجی *پیش از* نخستین نوشتن همهٔ خطاها را
   جمع می‌کند (پس با یک حسابِ خراب، بقیهٔ تنظیمات بی‌صدا عوض نمی‌شوند)، POST
   ناقص بقیهٔ حساب‌ها را پاک نمی‌کند، و نتیجه با ``old``/``new`` در تاریخچه
   می‌نشیند.

و یک تستِ «مصرف‌کنندهٔ واقعی»: حسابی که از همین صفحه ذخیره می‌شود، واقعاً
توسط ماژول چک به‌کار گرفته می‌شود -- وگرنه صفحه دکور است.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from ledger.models import (Account, AccountRole, AuditLog, FiscalYear,
                           LedgerSetting, MemberAccess, Party)
from ledger.services.cheques import create_cheque
from ledger.services.company_settings import (ACCOUNT_FIELDS,
                                              ACCOUNT_FIELD_NAMES,
                                              UnknownSettingField, get_setting,
                                              save_setting)

User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
URL = 'ledger:panel_settings'
SAVE_URL = 'ledger:panel_settings_save'
PW = 'x12345!'
LONG_UNIT = '۱' * 21  # بیش از ``max_length=20`` -- باید سمت سرور رد شود


# ----------------------------------------------------------------- زیرساخت
class _SettingsBase(TestCase):
    def setUp(self):
        self.root = User.objects.create_user(username='root', password=PW,
                                             is_superuser=True, is_staff=True)
        self.co = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        for company in (self.co, self.other):
            FiscalYear.objects.create(company=company, name='۱۴۰۴',
                                      start_date=FY_START, end_date=FY_END,
                                      is_active=True)

        # حساب‌های قابل‌ثبت و فعالِ شرکت الف (همان چیزی که فرم پیشنهاد می‌دهد)
        self.sales = self._account(self.co, '4101', 'فروش', Account.Type.INCOME,
                                   Account.Nature.CREDIT)
        self.ar = self._account(self.co, '1102', 'حساب‌های دریافتنی',
                                Account.Type.ASSET)
        self.cheques_recv = self._account(self.co, '1202', 'اسناد دریافتنی چک',
                                          Account.Type.ASSET)
        # سه حسابی که *نباید* در لیست بیایند و ذخیره‌شان باید خطا بدهد:
        self.group_acc = self._account(self.co, '1', 'کل (گروه)',
                                       Account.Type.ASSET, is_postable=False)
        self.inactive_acc = self._account(self.co, '1109', 'حساب راکد',
                                          Account.Type.ASSET, is_active=False)
        # شرکت ب: کدِ مشابه، تا نشتی در تست دیده شود
        self.other_sales = self._account(self.other, '4101', 'فروش ب',
                                         Account.Type.INCOME,
                                         Account.Nature.CREDIT)

        self.customer = Party.objects.create(company=self.co, name='مشتری الف',
                                             default_account=self.ar)

    # -- سازنده‌ها
    def _account(self, company, code, name, atype, nature=None, **kw):
        if nature is None:
            nature = (Account.Nature.CREDIT if atype in (Account.Type.INCOME,
                                                         Account.Type.EQUITY,
                                                         Account.Type.LIABILITY)
                      else Account.Nature.DEBIT)
        return Account.objects.create(company=company, code=code, name=name,
                                      type=atype, nature=nature, **kw)

    def _member(self, name, company=None, *, role=Role.EMPLOYEE,
                perms=None, status=Status.ACTIVE):
        company = company or self.co
        user = User.objects.create_user(username=name, password=PW)
        member = CompanyMember.objects.create(user=user, company=company,
                                              role=role, status=status)
        if perms is not None:
            account_role = AccountRole.objects.create(company=company,
                                                      name=f'نقش-{name}',
                                                      permissions=list(perms))
            MemberAccess.objects.create(member=member, role=account_role)
        return user

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password=PW))

    def _form(self, **overrides):
        """«بدنهٔ کاملِ فرم» -- همهٔ نامیدان‌ها با مقدارِ خالی، به‌علاوهٔ واحد پول.
        این عیناً کاری است که مرورگر با فرمِ دست‌نخورده می‌فرستد.
        """
        data = {'currency_unit': 'تومان'}
        data.update({name: '' for name in ACCOUNT_FIELD_NAMES})
        data.update(overrides)
        return data

    # -- فراخوانی
    def get_page(self, **params):
        return self.client.get(reverse(URL), params or None)

    def save(self, **overrides):
        return self.client.post(reverse(SAVE_URL), self._form(**overrides))

    # -- سنجش
    def audit_rows(self, company=None):
        return AuditLog.objects.filter(
            company=company or self.co,
            action=AuditLog.Action.SETTING_UPDATE).order_by('pk')


# ------------------------------------------------------------------ دروازه
class SettingsGateTests(_SettingsBase):
    def test_anonymous_redirected_to_login(self):
        r = self.get_page()
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/login/', r['Location'])
        r = self.save(currency_unit='ریال')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/login/', r['Location'])

    def test_superuser_can_open_and_save(self):
        self._login(self.root)
        self.assertEqual(self.get_page().status_code, 200)
        self.assertEqual(self.save(currency_unit='ریال').status_code, 302)

    def test_view_only_member_sees_readonly_form(self):
        self._login(self._member('viewer', perms=['setting.view']))
        r = self.get_page()
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['can_edit'])
        body = r.content.decode()
        self.assertIn('disabled', body)
        self.assertIn('فقط اجازهٔ دیدن', body)

    def test_view_only_member_cannot_save(self):
        self._login(self._member('viewer', perms=['setting.view']))
        self.assertEqual(self.save(currency_unit='ریال').status_code, 403)
        self.assertFalse(LedgerSetting.objects.filter(company=self.co).exists())
        self.assertFalse(self.audit_rows().exists())

    def test_edit_only_member_can_open(self):
        """رگرسیون: دروازهٔ تک‌مجوزی، کاربرِ «فقط ویرایش» را با ۴۰۳ می‌زد.

        یعنی کسی که مجوز ذخیره را دارد ولی «مشاهده» را ندارد، نه صفحه را باز
        می‌کرد نه می‌توانست از طریق URL مستقیم چیزی بنویسد -- در حالی که POST
        اجازه‌اش را داشت. ناسازگاریِ گیتِ خواندن و نوشتن، باگ است نه سیاست.
        """
        self._login(self._member('editor', perms=['setting.edit']))
        r = self.get_page()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['can_edit'])

    def test_edit_only_member_can_save(self):
        self._login(self._member('editor', perms=['setting.edit']))
        self.assertEqual(self.save(currency_unit='ریال').status_code, 302)
        self.assertEqual(get_setting(self.co).currency_unit, 'ریال')

    def test_setting_wildcard_grants_edit(self):
        self._login(self._member('boss', perms=['setting.*']))
        self.assertTrue(self.get_page().context['can_edit'])
        self.assertEqual(self.save().status_code, 302)

    def test_company_manager_edits_via_signal_grant(self):
        # مدیر شرکت از کاتالوگِ نقش مجوز تنظیمات *نمی‌گیرد*، ولی سیگنالِ
        # ``ensure_manager_access`` برایش نقش سیستمی «مدیر شرکت» با
        # ``permissions=['*']`` می‌سازد؛ پس دروازهٔ تنظیمات را هم باز می‌بیند.
        # این تست همان رفتارِ ثبت‌شده را قفل می‌کند: اگر روزی سیگنال برداشته
        # شود، صفحه برای مدیر شرکت ۴۰۳ می‌دهد و اینجا خبردار می‌شویم.
        manager = self._member('manager', role=Role.MANAGER)
        self._login(manager)
        r = self.get_page()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['can_edit'])
        self.assertEqual(self.save(currency_unit='ریال').status_code, 302)
        self.assertEqual(get_setting(self.co).currency_unit, 'ریال')

    def test_member_without_permission_is_403(self):
        self._login(self._member('noperm', perms=[]))
        self.assertEqual(self.get_page().status_code, 403)
        self.assertEqual(self.save().status_code, 403)

    def test_member_with_only_crm_perms_is_403(self):
        self._login(self._member('crm', perms=['crm.lead.view']))
        self.assertEqual(self.get_page().status_code, 403)

    def test_blocked_member_goes_to_pending(self):
        user = self._member('blocked', perms=['setting.view', 'setting.edit'],
                            status=Status.BLOCKED)
        self._login(user)
        r = self.get_page()
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/pending', r['Location'])
        self.assertIn('/accounts/pending', self.save()['Location'])

    def test_user_without_membership_goes_to_pending(self):
        self._login(User.objects.create_user(username='stranger', password=PW))
        self.assertIn('/accounts/pending', self.get_page()['Location'])

    def test_get_writes_nothing(self):
        """خواندن تنظیمات نباید ``LedgerSetting`` بسازد یا تاریخچه بنویسد.

        صفحه برای هر شرکتِ بی‌تنظیم هم باز می‌شود؛ اگر GET می‌نوشت، «دیدنِ
        صفحه» برای هر شرکتی یک رکورد و سطر تاریخچه می‌ساخت.
        """
        self._login(self._member('viewer', perms=['setting.view']))
        self.get_page()
        self.assertFalse(LedgerSetting.objects.exists())
        # سنجش روی اکشنِ خودِ ماژول است و نه ``AuditLog.objects.exists()``:
        # سیگنالِ ``user_logged_in`` سطر ``login`` می‌نویسد، پس وجودِ *هر* سطری
        # ربطی به این صفحه ندارد و تست به ورودِ خودش گره می‌خورد.
        self.assertFalse(self.audit_rows().exists())

    def test_permission_check_is_server_side_not_only_in_template(self):
        """دروازه در ویو است: فرمِ غیرفعال در HTML دکور است، نه کنترل."""
        viewer = self._member('viewer2', perms=['setting.view'])
        self._login(viewer)
        # دروازهٔ POST سخت‌تر است: «دیدن» کافی نیست و باید ۴۰۳ بگیرد (نه ریدایرکت
        # و نه ``KeyError`` روی هدرِ ``Location``).
        r = self.save(currency_unit='ریال')
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(get_setting(self.co))
        self.assertFalse(self.audit_rows().exists())


# -------------------------------------------------------------- قفل شرکت
class SettingsCompanyScopeTests(_SettingsBase):
    def test_non_superuser_cannot_switch_company(self):
        user = self._member('member', perms=['setting.view'])  # فقط عضو شرکت الف
        self._login(user)
        r = self.get_page(company=str(self.other.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['company'], self.co)
        body = r.content.decode()
        self.assertIn('شرکت الف', body)
        self.assertNotIn('شرکت ب', body)

    def test_non_superuser_cannot_save_to_other_company(self):
        self._login(self._member('member', perms=['setting.view', 'setting.edit']))
        r = self.client.post(reverse(SAVE_URL) + f'?company={self.other.pk}',
                             self._form())
        self.assertEqual(r.status_code, 302)
        self.assertTrue(LedgerSetting.objects.filter(company=self.co).exists())
        self.assertFalse(LedgerSetting.objects.filter(company=self.other).exists())

    def test_superuser_can_target_company(self):
        self._login(self.root)
        r = self.client.post(reverse(SAVE_URL) + f'?company={self.other.pk}',
                             self._form(currency_unit='درهم'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(get_setting(self.other).currency_unit, 'درهم')
        self.assertIsNone(get_setting(self.co))

    def test_broken_company_param_is_ignored(self):
        self._login(self.root)
        for bad in ('abc', '', '1;drop', '-3'):
            r = self.get_page(company=bad)
            self.assertEqual(r.status_code, 200, bad)
        self.assertEqual(self.get_page(company='abc').context['company'], self.co)

    def test_account_options_exclude_group_and_inactive(self):
        self._login(self.root)
        pks = {a.pk for a in self.get_page().context['accounts']}
        self.assertIn(self.sales.pk, pks)
        self.assertNotIn(self.group_acc.pk, pks)
        self.assertNotIn(self.inactive_acc.pk, pks)
        self.assertNotIn(self.other_sales.pk, pks)

    def test_account_options_are_limited_to_own_company(self):
        self._login(self.root)
        pks = {a.pk for a in self.get_page().context['accounts']}
        self.assertEqual(
            set(Account.objects.filter(pk__in=pks)
                .values_list('company_id', flat=True)), {self.co.pk})

    def test_options_never_suggest_an_account_that_save_would_reject(self):
        """هر حسابی که در لیست است باید ذخیره‌اش قبول شود (یکدستیِ پیشنهاد)."""
        self._login(self.root)
        for acc in self.get_page().context['accounts']:
            r = self.save(sales_account=acc.pk)
            self.assertEqual(r.status_code, 302, acc.code)
            self.assertEqual(get_setting(self.co).sales_account_id, acc.pk)


# ------------------------------------------------------------- خواندن فرم
class SettingsReadTests(_SettingsBase):
    def setUp(self):
        super().setUp()
        self.setting = LedgerSetting.objects.create(company=self.co,
                                                    currency_unit='ریال',
                                                    sales_account=self.sales)

    def test_selected_and_current_reflect_saved_setting(self):
        self._login(self.root)
        r = self.get_page()
        self.assertEqual(r.context['currency_unit'], 'ریال')
        by_field = {row['field']: row for row in r.context['fields']}
        self.assertEqual(by_field['sales_account']['selected'], str(self.sales.pk))
        self.assertEqual(by_field['sales_account']['account'], self.sales)
        self.assertIsNone(by_field['ar_account']['account'])

    def test_body_shows_current_value_and_code(self):
        self._login(self.root)
        body = self.get_page().content.decode()
        self.assertIn('اکنون: 4101', body)
        self.assertIn('ریال', body)

    def test_default_currency_unit_when_nothing_saved(self):
        LedgerSetting.objects.filter(company=self.co).delete()
        self._login(self.root)
        self.assertEqual(self.get_page().context['currency_unit'], 'تومان')


# ------------------------------------------------------------- نوشتن فرم
class SettingsSaveTests(_SettingsBase):
    def test_first_save_creates_row_and_one_audit(self):
        self._login(self.root)
        r = self.save(currency_unit='ریال', sales_account=self.sales.pk)
        # بازگشت باید به صفحهٔ *خواندنی* باشد، نه به ``request.path`` (که همان
        # مسیرِ POST-only است و با GET ``require_GET`` رویش ۴۰۵ می‌دهد).
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], reverse(URL))
        self.assertEqual(self.client.get(r['Location']).status_code, 200)
        setting = get_setting(self.co)
        self.assertEqual(setting.currency_unit, 'ریال')
        self.assertEqual(setting.sales_account_id, self.sales.pk)
        rows = self.audit_rows()
        self.assertEqual(rows.count(), 1)
        self.assertIsNone(rows.first().old_data)
        self.assertEqual(rows.first().new_data['currency_unit'], 'ریال')
        self.assertEqual(rows.first().user, self.root)

    def test_second_save_updates_same_row(self):
        self._login(self.root)
        self.save(currency_unit='ریال')
        self.save(currency_unit='درهم', sales_account=self.sales.pk)
        self.assertEqual(LedgerSetting.objects.filter(company=self.co).count(), 1)
        rows = list(self.audit_rows())
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].old_data, None)
        self.assertEqual(rows[1].old_data['currency_unit'], 'ریال')
        self.assertEqual(rows[1].new_data['currency_unit'], 'درهم')
        # ``new_data`` اسنپ‌شات است (کد + نام)، نه نامِ خام: سؤالِ حسابرس
        # «چه‌کسی کدام حساب را گذاشت» باید از خودِ سطر جواب بگیرد.
        label = dict(ACCOUNT_FIELDS)['sales_account']
        self.assertEqual(rows[1].new_data['sales_account'],
                         f'{label}: {self.sales.code} — {self.sales.name}')

    def test_partial_post_keeps_other_accounts(self):
        """رگرسیون: POST ناقص نباید بقیهٔ تنظیمات را بی‌صدا پاک کند.

        ویو همهٔ نامیدان‌ها را با ``''`` می‌فرستاد، پس ذخیرهٔ فقط یک فیلد،
        بقیهٔ حساب‌های پیش‌فرض را خالی می‌کرد و ماژول‌های خرید/فروش بی‌صدا
        سند نمی‌ساختند.
        """
        self._login(self.root)
        self.save(ar_account=self.ar.pk, sales_account=self.sales.pk,
                  cheques_receiving_account=self.cheques_recv.pk)
        self.client.post(reverse(SAVE_URL), {'currency_unit': 'ریال'})
        setting = get_setting(self.co)
        self.assertEqual(setting.currency_unit, 'ریال')
        self.assertEqual(setting.ar_account_id, self.ar.pk)
        self.assertEqual(setting.sales_account_id, self.sales.pk)
        self.assertEqual(
            setting.cheques_receiving_account_id, self.cheques_recv.pk)

    def test_blank_explicitly_clears_a_field(self):
        self._login(self.root)
        self.save(ar_account=self.ar.pk)
        # خالی‌کردنِ صریح یعنی «پاک کن»؛ ولی فقط وقتی نامیدان *فرستاده* شود.
        self.client.post(reverse(SAVE_URL), {'currency_unit': 'تومان',
                                             'ar_account': ''})
        self.assertIsNone(get_setting(self.co).ar_account_id)

    def test_redirect_keeps_company_query(self):
        self._login(self.root)
        r = self.client.post(reverse(SAVE_URL) + f'?company={self.other.pk}',
                             self._form())
        # ``assertIn(reverse(URL), ...)`` اینجا *همیشه* پاس می‌شد چون مسیرِ save
        # خودش شاملِ رشتهٔ مسیرِ settings است؛ پس انتظارِ کامل و دقیق.
        self.assertEqual(r['Location'],
                         f'{reverse(URL)}?company={self.other.pk}')
        # و مهم‌تر: مقصد باید واقعاً با GET باز شود (مسیرِ POST-only نه).
        self.assertEqual(self.client.get(r['Location']).status_code, 200)

    def test_redirect_after_save_is_gettable(self):
        """رگرسیون ۴۰۵: بازگشت به ``request.path`` یعنی همان مسیرِ POST-only."""
        self._login(self.root)
        r = self.save(currency_unit='ریال')
        self.assertEqual(r['Location'], reverse(URL))
        follow = self.client.get(r['Location'])
        self.assertEqual(follow.status_code, 200)
        self.assertEqual(follow.context['currency_unit'], 'ریال')

    def test_currency_unit_is_stripped(self):
        self._login(self.root)
        self.save(currency_unit='  ریال  ')
        self.assertEqual(get_setting(self.co).currency_unit, 'ریال')

    def test_service_rejects_unknown_field(self):
        """نامیدانِ ناشناخته خطاست، نه «بی‌اثر» -- تایپو باید صدا کند."""
        with self.assertRaises(UnknownSettingField):
            save_setting(self.co, self.root,
                         accounts={'salesaccount': self.sales.pk})

    def test_setting_saved_here_is_used_by_the_cheque_module(self):
        """مصرف‌کنندهٔ واقعی: حساب اسناد چک از همین صفحه خوانده می‌شود."""
        def make_cheque():
            return create_cheque(self.co, self.root,
                                 direction='receive', party=self.customer,
                                 amount='1000000', cheque_no='CH-1',
                                 issue_date=FY_START,
                                 due_date=FY_START + timedelta(days=30))

        with self.assertRaises(ValidationError):   # پیش از تنظیم
            make_cheque()

        self._login(self.root)
        self.assertEqual(
            self.save(cheques_receiving_account=self.cheques_recv.pk).status_code,
            302)
        cheque = make_cheque()                      # پس از تنظیم
        self.assertTrue(cheque.voucher.lines
                        .filter(account=self.cheques_recv).exists())


# --------------------------------------------------------- اعتبارسنجی
class SettingsValidationTests(_SettingsBase):
    def _save_and_check(self, response, key, fragment):
        self.assertEqual(response.status_code, 200)
        errors = response.context['errors']
        self.assertIn(key, errors)
        self.assertIn(fragment, ' '.join(errors[key]))
        self.assertEqual(len(response.context['error_items']), len(errors))

    def test_blank_currency_unit_rejected(self):
        self._login(self.root)
        r = self.save(currency_unit='   ')
        self._save_and_check(r, 'currency_unit', 'خالی باشد')
        self.assertFalse(LedgerSetting.objects.exists())

    def test_overlong_currency_unit_rejected(self):
        self._login(self.root)
        r = self.save(currency_unit=LONG_UNIT)
        self._save_and_check(r, 'currency_unit', 'حداکثر')
        self.assertFalse(LedgerSetting.objects.exists())

    def test_other_company_account_rejected(self):
        self._login(self.root)
        r = self.save(sales_account=self.other_sales.pk)
        self._save_and_check(r, 'sales_account', 'متعلق به این شرکت نیست')
        self.assertFalse(LedgerSetting.objects.exists())

    def test_group_account_rejected(self):
        self._login(self.root)
        r = self.save(sales_account=self.group_acc.pk)
        self._save_and_check(r, 'sales_account', 'گروهی است')
        self.assertFalse(LedgerSetting.objects.exists())

    def test_inactive_account_rejected(self):
        self._login(self.root)
        r = self.save(ar_account=self.inactive_acc.pk)
        self._save_and_check(r, 'ar_account', 'غیرفعال است')
        self.assertFalse(LedgerSetting.objects.exists())

    def test_non_numeric_account_rejected(self):
        self._login(self.root)
        r = self.save(sales_account='abc')
        self._save_and_check(r, 'sales_account', 'معتبر نیست')

    def test_all_errors_collected_before_any_write(self):
        """خطاها یک‌جا برمی‌گردند و *هیچ* مقدار دیگری هم تغییر نکرده است.

        این همان چیزی است که صفحه به کاربر وعده می‌دهد؛ اگر اعتبارسنجی حینِ
        حلقه occur می‌کرد، حسابِ درستِ اول ذخیره و به خطای دوم می‌رسیدیم.
        """
        self._login(self.root)
        r = self.save(currency_unit='', ar_account=self.inactive_acc.pk,
                      sales_account=self.other_sales.pk)
        self.assertEqual(len(r.context['error_items']), 3)
        self.assertFalse(LedgerSetting.objects.exists())
        self.assertFalse(self.audit_rows().exists())

    def test_error_items_use_persian_labels(self):
        self._login(self.root)
        r = self.save(currency_unit='', sales_account='abc')
        labels = {e['label'] for e in r.context['error_items']}
        # برچسب از ``ACCOUNT_FIELDS`` می‌آید؛ «واحد پول شرکت» در کد وجود ندارد
        # و اگر روزی عوض شد، همین‌جا متوجهش می‌شویم.
        self.assertEqual(labels, {'واحد پول', 'حساب فروش'})
        body = r.content.decode()
        self.assertNotIn('sales_account:', body)

    def test_failed_post_reflects_posted_values(self):
        """رگرسیون: بعد از خطا، عیناً ورودیِ کاربر باید برگردد.

        ``or 'تومان'`` باعث می‌شد ورودیِ خالی به «تومان» نشان داده شود؛
        کاربر گمان می‌کرد ذخیره شده است.
        """
        self._login(self.root)
        r = self.save(currency_unit='', sales_account=self.other_sales.pk)
        self.assertEqual(r.context['currency_unit'], '')
        body = r.content.decode()
        self.assertIn('value=""', body.replace("value=''", "value=\"\""))

    def test_unknown_field_post_is_ignored_at_the_view(self):
        """نامیدانِ ناشناخته از دروازه رد نمی‌شود؛ نه ۵۰۰ می‌سازد نه چیزی می‌نویسد.

        دو لایه نگهبانی است:

        ۱. ویو دیکشنری را فقط از ``ACCOUNT_FIELD_NAMES`` می‌سازد، پس کلیدِ
           اشتباه (مثل ``salesaccount`` بی‌underscore) هرگز به سرویس نمی‌رسد.
        ۲. سرویس هم ``UnknownSettingField`` می‌دهد -- تایپوی *کد* باید صدا کند.

        انتظارِ غلطِ قدیمی این بود که کلیدِ ناشناخته تا سرویس برود و ۵۰۰ بدهد؛
        آن‌جا باگ نبود، قراردادِ ویو بود.
        """
        self._login(self.root)
        data = self._form()
        data['salesaccount'] = self.sales.pk
        r = self.client.post(reverse(SAVE_URL), data)
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(get_setting(self.co).sales_account)
        # لایهٔ دوم: اگر روزی ویو فیلتر را بردارد، سرویس باید صدا کند نه بنویسد
        with self.assertRaises(UnknownSettingField):
            save_setting(self.co, self.root, accounts={'salesaccount': '4101'})
