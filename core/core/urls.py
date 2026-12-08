from django.urls import path
from django.urls import include
from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/users/', include('users.urls')),
    path('api/content/', include('content.urls')),
    path('api/mails/', include('mails.urls')),
    path('api/ai/', include('ai.urls')),
    path('api/plans/', include('plans.urls')),
    path('api/payments/', include('payments.urls')),
    path('api/manage/creative/', include('creative.urls_manage')),
    path('api/manage/subscriptions/', include('subscriptions.urls_manage')),
    path('api/manage/', include('adminapi.urls')),
    path('api/bot/', include('botapi.urls')),
    path('api/cartoon/', include('cartoon.urls')),
    path('api/vstudio/', include('vstudio.urls')),
    path('api/merge/', include('merge.urls')),
    path('api/creative/', include('creative.urls')),
    path('api/creators/', include('creators.urls')),
    path('api/academy/', include('academy.urls')),
    path('api/subscriptions/', include('subscriptions.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL,
                          document_root=settings.MEDIA_ROOT)
