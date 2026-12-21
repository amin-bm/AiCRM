# -*- coding: utf-8 -*-
"""نگهبانِ enumِ تاریخچه — هیچ اکشنی گمنام و هیچ اکشنی مرده نباشد.

چرا این فایل لازم شد: تا دیروز ``AuditLog.Action`` چهارده عضو داشت ولی کد،
چهل خانواده می‌نوشت. نه‌تنها سی‌اکشن در enum اعلام نشده بود (پس در فیلترِ
ادمین *پیدا نمی‌شدند*)، بلکه سه اکشنِ اعلام‌شده — ``login``، ``logout`` و
``login_failed`` — هیچ‌جا نوشته نمی‌شدند، با اینکه نامشان می‌گفت ثبت می‌شوند.
هر دو شکاف از یک Cause: enum هیچ‌کس را مجبور نمی‌کرد با واقعیت هم‌خط بماند.

پس دو جهت تست می‌شود:

1. **گمنام ممنوع**: هر ``log_event`` در ریپو اکشنِ اعلام‌شده می‌گیرد.
2. **مرده ممنوع**: هر عضوِ enum جایی نوشته می‌شود (یا مستقیم، یا از مسیرِ
   ``_safe_session_event`` که اکشن را *متغیر* به ``log_event`` می‌دهد).

و چون چهار اکشن *پویا*اند (``inventory.movement.transfer_in``)، دو نگهبانِ
دیگر هم هست: واژه‌نامهٔ واریانت‌ها باید با enumِ خودِ مدل یکی باشد، و فیلترِ
ادمین باید همه را ببیند.

پیمایش با ``ast`` انجام می‌شود نه با ``grep``، چون کدِ واقعی سه شکل دارد
(رشته، عضوِ enum، و f-string) و جست‌وجوی متنی هیچ‌کدام را درست تشخیص نمی‌دهد.
"""
import ast
import os
from pathlib import Path
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model, login as auth_login, logout as auth_logout
from django.contrib.auth.signals import user_login_failed
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, SimpleTestCase, TestCase

from companies.models import Company
from inventory.models import StockMovement, WarehouseDoc

from .admin import AuditActionFilter, AuditLogAdmin
from .models import AuditLog
from .services.audit import UnknownAuditAction, is_declared, log_event

User = get_user_model()

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {'__pycache__', '.git', '.venv', 'venv', 'node_modules', '.mypy_cache',
             'staticfiles', 'media'}

# فراخوانی‌هایی که اکشنشان *متغیر* است و با AST حل نمی‌شود. هر ردیف باید
# دلیلی داشته باشد؛ این یکی تنها ردیفِ مجاز است چون ``_safe_session_event``
# اکشنِ ثابت می‌گیرد (``AuditLog.Action.LOGIN``) و همان در جهت‌ی «مرده
# ممنوع» از راهِ ``_referenced_members`` شمرده می‌شود.
INDIRECT_CALL_SITES = {('ledger/signals.py', '_safe_session_event')}

# کدهایی که قالبِ ``app.action`` را رعایت نمی‌کنند: قدیمی‌اند و سطرهای
# تاریخچه append-only است، پس تغییرِ کد یعنی شکستنِ تاریخ به دو تکهٔ ناهمگون.
# ``login``/``logout``/``login_failed`` رویدادِ *نشست*اند (به شرکتی گره نخورده)
# و ``permission_change``/``export`` از پیشِ این کار بودند.
LEGACY_CODES = {'login', 'logout', 'login_failed', 'permission_change', 'export'}


def _python_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            if fn.endswith('.py'):
                yield Path(base) / fn


def _walk(node, fn='<module>'):
    """پیمایش درخت با ردیابیِ تابعِ میزبان (برای ``INDIRECT_CALL_SITES``)."""
    for child in ast.iter_child_nodes(node):
        name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
        yield child, name
        yield from _walk(child, name)


def _action_arg(node):
    """سومین آرگومانِ ``log_event`` را هرطور که نوشته شده برگردان.

    ``log_event(company, user, action, ...)`` — ولی اگر کسی ``action=`` را
    کلیدواژه‌ای داده باشد، نباید اشتباهاً «متغیرِ ناشناخته» شمرده شود.
    """
    if len(node.args) > 2:
        return node.args[2]
    for kw in node.keywords:
        if kw.arg == 'action':
            return kw.value
    return None


def _is_test_module(path):
    """آیا این ماژول *تست* است؟

    تست‌ها عمداً کدِ اعلام‌نشده می‌فرستند تا ثابت شود دروازه کار می‌کند
    (``test_unknown_action_raises``). اگر گاردِ «گمنام ممنوع» آن‌ها را هم
    ببیند، ابداً شکست می‌خورد؛ پس از پیمایشِ گارد بیرون‌اند. ولی
    ``_referenced_members`` همان‌ها را هم می‌بیند، چون «اکشنِ مرده» یعنی
    هیچ‌جای پروژه — حتی در تست — نوشته نمی‌شود.
    """
    return any(part.startswith('test') for part in path.relative_to(ROOT).parts)


def _scan():
    """``(relpath, lineno, enclosing_fn, kind, value)`` برای هر فراخوانیِ ``log_event``.

    ``kind`` یکی از ``enum`` (``AuditLog.Action.X``)، ``static`` (رشتهٔ ثابت)،
    ``dynamic`` (f-string با پیشوندِ ``inventory.…``) و ``indirect`` است.
    توجه: در ``enum`` مقدارِ برگشتی *نامِ عضو* است، نه مقدارِ آن.
    """
    out = []
    for path in _python_files():
        if _is_test_module(path):
            continue
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node, fn in _walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Name) and func.id == 'log_event'):
                continue
            arg = _action_arg(node)
            if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Attribute):
                out.append((rel, node.lineno, fn, 'enum', arg.attr))
            elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append((rel, node.lineno, fn, 'static', arg.value))
            elif isinstance(arg, ast.JoinedStr):
                # f'inventory.movement.{kind}' ⇒ قطعاتِ ثابت با نقطهٔ انتهایی
                # می‌آیند، ولی کلیدِ ``DYNAMIC_ACTIONS`` بی‌نقطه است.
                prefix = ''.join(p.value for p in arg.values
                                 if isinstance(p, ast.Constant)).rstrip('.')
                out.append((rel, node.lineno, fn, 'dynamic', prefix))
            else:
                out.append((rel, node.lineno, fn, 'indirect', None))
    return out


def _written_codes(calls):
    """کدهایی که *واقعاً نوشته می‌شوند*: از فراخوانیِ مستقیم + عضوهای ارجاع‌شده.

    مسیرِ غیرمستقیم (``_safe_session_event``) اکشن را متغیر به ``log_event``
    می‌دهد، پس ``_scan`` چیزی از آن نمی‌بیند؛ ``_referenced_members`` همان
    ``AuditLog.Action.X``های ارجاع‌شده در سراسر ریپو را جبران می‌کند.
    """
    written = set()
    for _, _, _, kind, value in calls:
        if kind == 'enum':
            written.add(AuditLog.Action[value].value)   # نامِ عضو → مقدار
        elif kind == 'static':
            written.add(value)
        # ``dynamic`` کلِ خانواده را می‌نویسد و پیشوندش عضوِ enum نیست.
    referenced = set()
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute)
                    and node.value.attr == 'Action' and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == 'AuditLog'):
                referenced.add(node.attr)
    return written, referenced


class AuditActionRepoGuardTests(SimpleTestCase):
    """نگهبان‌های ایستا — بدون دیتابیس، چون سؤال «کد چه گفته» است نه «داده چه بود»."""

    def test_every_log_event_action_is_declared(self):
        """هیچ فراخوانی‌ای اکشنِ اعلام‌نشده نمی‌فرستد (وگرنه در فیلتر ادمین گم است)."""
        calls = _scan()
        undeclared, indirect = [], []
        for rel, lineno, fn, kind, value in calls:
            if kind == 'indirect':
                if (rel, fn) not in INDIRECT_CALL_SITES:
                    indirect.append(f'{rel}:{lineno} ({fn})')
                continue
            if kind == 'dynamic':
                if value not in AuditLog.DYNAMIC_ACTIONS:
                    undeclared.append(f'{rel}:{lineno} → {value}*')
                continue
            if kind == 'enum':
                if value not in AuditLog.Action.__members__:
                    undeclared.append(f'{rel}:{lineno} → AuditLog.Action.{value}')
            elif not is_declared(value):
                # ``is_declared`` کدِ کاملِ پویا ('inventory.movement.transfer_in')
                # را هم می‌پذیرد، نه فقط عضوهای enum.
                undeclared.append(f'{rel}:{lineno} → {value}')
        self.assertEqual(indirect, [], 'فراخوانیِ اکشن-متغیرِ ناشناخته: ' + ', '.join(indirect))
        self.assertEqual(undeclared, [], 'اکشنِ اعلام‌نشده: ' + ', '.join(undeclared))

    def test_no_declared_action_is_dead(self):
        """عضوی که هیچ‌جا نوشته نمی‌شود، وعدهٔ دروغین است (دقیقاً همان باگ ``login``)."""
        written, referenced = _written_codes(_scan())
        dead = [member.value for member in AuditLog.Action
                if member.value not in written and member.name not in referenced]
        self.assertEqual(dead, [], 'اکشنِ مرده (اعلام شده، نوشته نشده): ' + ', '.join(dead))

    def test_static_action_codes_follow_naming_convention(self):
        """کدهای تازه باید ``app.action`` باشند؛ پنج کدِ قدیمی استثنا دارند."""
        odd = [value for value in AuditLog.Action.values
               if '.' not in value and value not in LEGACY_CODES]
        self.assertEqual(odd, [], 'کدِ بدون پیشوند: ' + ', '.join(odd))

    def test_dynamic_variants_match_the_models_enums(self):
        """واژه‌نامهٔ واریانت باید با enumِ مدل یکی باشد — نه بیشتر، نه کمتر.

        این همان درزی است که فیلترِ ادمین را می‌بندد: اگر ``Kind`` جدیدی به مدل
        اضافه شود و واژه‌نامه به‌روز نشود، سطر نوشته می‌شود ولی برچسبِ فارسی
        و ردیفِ فیلتر غایب می‌ماند.
        """
        movement = {key for key, _ in StockMovement.Kind.choices}
        self.assertEqual(set(AuditLog.DYNAMIC_VARIANTS['inventory.movement']), movement)

        doc_kinds = {key for key, _ in WarehouseDoc.Kind.choices}
        self.assertEqual(set(AuditLog._DOC_KIND_LABELS), doc_kinds)
        for prefix in ('inventory.doc_create', 'inventory.doc_approve', 'inventory.doc_cancel'):
            self.assertEqual(set(AuditLog.DYNAMIC_VARIANTS[prefix]), doc_kinds, prefix)

    def test_label_for_declared_codes_is_human(self):
        """برچسبِ هر کدِ اعلام‌شده باید فارسی و خوانا باشد، نه خودِ کد."""
        for code, _label in AuditLog.filter_choices():
            label = AuditLog.label_for(code)
            self.assertNotEqual(label, code, code)
            self.assertTrue(label.strip(), code)

    def test_label_for_unknown_action_returns_the_code(self):
        """اکشنِ ناشناس باید *خودش* را برگرداند؛ برچسبِ غلط از بی‌برچسبی بدتر است."""
        self.assertEqual(AuditLog.label_for('nope.nope'), 'nope.nope')
        self.assertEqual(AuditLog.label_for('inventory.movement.brand_new'),
                         'تراکنش موجودی — brand_new')

    def test_filter_choices_is_complete_and_unique(self):
        """فیلترِ ادمین باید ایستاها *و* همهٔ واریانت‌های پویا را داشته باشد."""
        codes = [code for code, _ in AuditLog.filter_choices()]
        self.assertEqual(len(codes), len(set(codes)), 'کد تکراری در فیلتر ادمین')
        self.assertEqual(set(codes),
                         set(AuditLog.Action.values) | set(AuditLog.filter_dynamic_codes()))


class AuditLogActionTests(TestCase):
    """``log_event`` باید دروازه باشد، نه لولهٔ بی‌نگهبان."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.user = User.objects.create_user(username='acc', password='x12345!')

    def test_undeclared_action_is_rejected_and_nothing_written(self):
        with self.assertRaises(UnknownAuditAction):
            log_event(self.company, self.user, 'voucher.createe', obj_repr='امتحان')
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_dynamic_action_is_accepted(self):
        log_event(self.company, self.user, 'inventory.movement.transfer_in',
                  label='StockMovement', obj_repr='انتقال ۱۰ عدد')
        row = AuditLog.objects.get()
        self.assertEqual(row.action, 'inventory.movement.transfer_in')
        self.assertEqual(row.model_name, 'StockMovement')

    def test_is_declared_covers_static_and_dynamic(self):
        self.assertTrue(is_declared('voucher.create'))
        self.assertTrue(is_declared(AuditLog.Action.LOGIN))
        self.assertTrue(is_declared('inventory.movement.sales_out'))
        self.assertFalse(is_declared('voucher.createe'))
        # پیشوندِ بی‌واریانت هم «اعلام‌شده» نیست: سطرِ تکه‌شده در فیلتر گم است.
        self.assertFalse(is_declared('inventory.movement.'))
        self.assertFalse(is_declared('inventory.movement'))

    # ── رویدادهای نشست ──

    def _request(self, ip='10.0.0.7'):
        """درخواستی با *نشستِ واقعی*: ``login``/``logout`` بدون آن کار نمی‌کنند.

        ``RequestFactory`` خالی، میانی‌های نشست را ندارد و ``auth_login`` روی
        ``request.session`` می‌شکند — یعنی تستی که فقط سطرهای لاگ را می‌بیند.
        """
        req = RequestFactory().get('/accounts/login/', REMOTE_ADDR=ip)
        SessionMiddleware(lambda r: None).process_request(req)
        return req

    def test_login_and_logout_are_recorded(self):
        req = self._request()
        auth_login(req, self.user)
        # ``RequestFactory`` هیچ میدل‌ویری ندارد؛ ``AuthenticationMiddleware``
        # همان کاری را می‌کند که اینجا دستی می‌کنیم، وگرنه ``auth_logout`` با
        # ``get_user(request)`` کاربر را نمی‌بیند و بی‌صدا هیچ نمی‌نویسد.
        req.user = self.user
        auth_logout(req)
        rows = list(AuditLog.objects.order_by('pk'))
        self.assertEqual([row.action for row in rows],
                         [AuditLog.Action.LOGIN, AuditLog.Action.LOGOUT])
        for row in rows:
            # رویدادِ نشست سراسری است: به شرکتی گره نخورده (کاربر چند شرکت دارد).
            self.assertIsNone(row.company_id)
            self.assertEqual(row.user_id, self.user.pk)
            self.assertEqual(row.ip, '10.0.0.7')
            self.assertEqual(row.model_name, 'auth.session')

    def test_login_failed_records_username_not_password(self):
        req = self._request('10.0.0.9')
        user_login_failed.send(sender=None, request=req,
                               credentials={'username': 'ghost', 'password': 'secret-pass'})
        row = AuditLog.objects.get()
        self.assertEqual(row.action, AuditLog.Action.LOGIN_FAILED)
        self.assertIsNone(row.user_id)
        self.assertEqual(row.object_repr, 'ghost')
        blob = ' '.join(str(getattr(row, field.name)) for field in AuditLog._meta.fields)
        self.assertNotIn('secret-pass', blob)

    def test_logout_without_a_user_writes_nothing(self):
        """خروجِ نشستی که هیچ کاربری نداشت: نه سطرِ بی‌محتوا، نه سنجشِ سؤالی."""
        auth_logout(self._request())
        self.assertEqual(AuditLog.objects.count(), 0)

    @mock.patch('ledger.signals.log_event', side_effect=RuntimeError('audit down'))
    def test_broken_audit_does_not_break_login(self, _mock):
        """خرابیِ تاریخچه نباید کسی را از سیستم بیرون بیندازد؛ ولی باید داد بزند."""
        with self.assertLogs('ledger.signals', level='ERROR') as logs:
            auth_login(self._request(), self.user)
        self.assertIn('audit down', '\n'.join(logs.output))
        self.assertEqual(AuditLog.objects.count(), 0)


class AuditActionAdminTests(TestCase):
    """فیلترِ ادمین باید کلِ خانواده‌ها را ببیند، با برچسبِ فارسی."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.user = User.objects.create_user(username='acc', password='x12345!')
        self.model_admin = AuditLogAdmin(AuditLog, admin.site)
        self.req = RequestFactory().get('/admin/ledger/auditlog/')

    def test_list_filter_uses_the_custom_filter(self):
        """بازگشت به ``list_filter = ('action',)`` فیلتر را نصفه می‌کند."""
        self.assertIn(AuditActionFilter, AuditLogAdmin.list_filter)
        self.assertNotIn('action', AuditLogAdmin.list_filter)

    def test_lookups_covers_dynamic_variants(self):
        lookups = AuditActionFilter(self.req, {}, AuditLog, self.model_admin).lookups(
            self.req, AuditLog)
        codes = [code for code, _ in lookups]
        self.assertIn('inventory.movement.transfer_in', codes)
        self.assertIn('voucher.create', codes)

    def test_filtering_by_dynamic_action(self):
        log_event(self.company, self.user, 'inventory.movement.transfer_in',
                  label='StockMovement')
        log_event(self.company, self.user, 'voucher.create', label='Voucher')
        # ``SimpleListFilter.__init__`` مقدار را ``value[-1]`` می‌خواند؛ یعنی
        # انتظار دارد مقدارها *فهرست* باشند (مثل querydictِ درخواست). رشتهٔ
        # ساده = آخرین حرفِ رشته ⇒ فیلترِ «action=n» و فهرستِ خالیِ بی‌دلیل.
        params = {'action': ['inventory.movement.transfer_in']}
        flt = AuditActionFilter(self.req, params, AuditLog, self.model_admin)
        qs = flt.queryset(self.req, AuditLog.objects.all())
        self.assertEqual([row.action for row in qs], ['inventory.movement.transfer_in'])

    def test_action_label_column_is_persian(self):
        log_event(self.company, self.user, 'inventory.movement.transfer_in',
                  label='StockMovement')
        row = AuditLog.objects.get()
        self.assertEqual(self.model_admin.action_label(row), 'تراکنش موجودی — ورود انتقال')

    def test_str_of_row_is_human(self):
        log_event(self.company, self.user, 'cheque.settle', label='Cheque')
        self.assertIn('تسویهٔ چک', str(AuditLog.objects.get()))
