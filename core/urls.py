from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),
    path('panel/', include('panel.urls')),
    path('panel/calls/', include('callaudit.urls')),
    path('', include('dashboard.urls')),
    path('contacts/', include('contacts.urls')),
    path('companies/', include('companies.urls')),
    path('deals/', include('deals.urls')),
    path('tasks/', include('tasks.urls')),
    path('reports/', include('finreports.urls')),
    path('ledger/', include('ledger.urls')),
    path('trading/', include('trading.urls')),
    path('warehouse/', include('inventory.urls')),
]

# در توسعه فایل‌های صوتی مکالمات (media/calls) از خود runserver سرو می‌شوند.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
