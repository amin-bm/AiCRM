"""ابزارهای مشترکِ سطح‌پایین (بدون وابستگی به هیچ ماژول).

این پکیج عمداً *اپ* نیست (در ``INSTALLED_APPS`` نیست): فقط توابعی که چند
ماژول لازم دارند و به مدل وابسته نیستند اینجا زندگی می‌کنند. قاعده: هر چیز
که ``models`` لازم دارد باید در ماژول خودش بماند.
"""
from __future__ import annotations

# پروکسی‌های معتبر: ستونِ اول *کلاینت* است. اگر روزی Reverse Proxy اضافه شد،
# ``REMOTE_ADDR`` آدرس پروکسی می‌شود و لاگِ حسابرسی برای همه یک IP می‌خورد —
# یعنی بی‌ارزش. تا آن روز ``None`` برمی‌گردد و فیلد تهی می‌ماند (بهتر از
# ثبتِ IP غلط).
_IP_HEADERS = ('HTTP_X_FORWARDED_FOR', 'HTTP_X_REAL_IP')


def client_ip(request):
    """IP واقعیِ درخواست یا ``None``.

    ``None`` یک پاسخ *درست* است و باید تهی ثبت شود: در تست‌ها و اجراهای
    محلی ``REMOTE_ADDR`` وجود ندارد، و ساختنِ یک IP ساختگی در تاریخچهٔ
    عملیات بدتر از بی‌اطلاعی است (حسابرس به آن تکیه می‌کند).

    در ``X-Forwarded-For`` فقط اولین آدرس برداشته می‌شود؛ بقیهٔ زنجیر را پروکسی‌ها
    اضافه می‌کنند و قابل اعتماد نیستند.
    """
    if request is None:
        return None
    meta = getattr(request, 'META', {})
    for header in _IP_HEADERS:
        raw = meta.get(header)
        if raw:
            first = str(raw).split(',')[0].strip()
            if first:
                return first
    return meta.get('REMOTE_ADDR') or None
