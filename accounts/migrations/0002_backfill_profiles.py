"""پروفایل ساختن برای کاربران موجود و تعیین نقش آن‌ها.

کاربرانی که قبل از اضافه‌شدن سیستم چندکاربره ساخته شده‌اند (superuser و
تک‌کاربره‌ها) پروفایل ندارند. این مایگریشن:
  * برای هر کاربر بی‌پروفایل یک پروفایل می‌سازد؛
  * superuserها را «مدیر / فعال» می‌کند (بدون کد عضویت)؛
  * بقیه را «کارمند / فعال» کرده و برایشان کد عضویت یکتا می‌سازد.

برگشت‌پذیر نیست به‌صورت معنایی، ولی داده‌ها را از بین نمی‌برد (noop).
"""
import secrets

from django.db import migrations

ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 8


def backfill(apps, schema_editor):
    User = apps.get_model('auth', 'User')
    Profile = apps.get_model('accounts', 'UserProfile')

    used = set(Profile.objects.exclude(join_code=None).values_list('join_code', flat=True))

    def new_code():
        while True:
            code = ''.join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
            if code not in used:
                used.add(code)
                return code

    for user in User.objects.all():
        profile, _created = Profile.objects.get_or_create(user=user)
        fields = []

        if user.is_superuser and profile.role != 'manager':
            profile.role = 'manager'
            profile.join_code = None
            fields += ['role', 'join_code']

        if profile.role == 'manager':
            if profile.status != 'active':
                profile.status = 'active'
                fields.append('status')
            if profile.join_code:
                profile.join_code = None
                fields.append('join_code')
        elif not profile.join_code:
            profile.join_code = new_code()
            fields.append('join_code')
            # تک‌کاربره‌های قدیمی را بلافاصله فعال نگه می‌داریم تا قفل نشوند.
            if profile.status == 'pending':
                profile.status = 'active'
                fields.append('status')

        if fields:
            profile.save(update_fields=fields + ['updated_at'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
