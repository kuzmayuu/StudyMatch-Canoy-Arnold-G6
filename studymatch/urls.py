import re

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve as serve_media

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("matching/", include("matching.urls")),
    # CSS/JS are served by WhiteNoise. Uploaded photos are served directly (coursework setup).
    # Note: free hosts wipe local files on redeploy, so uploaded photos may disappear.
    re_path(r"^%s(?P<path>.*)$" % re.escape(settings.MEDIA_URL.lstrip("/")), serve_media, {"document_root": settings.MEDIA_ROOT}),
]
