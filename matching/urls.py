from django.urls import path

from . import views

app_name = "matching"

urlpatterns = [
    # Administrator: subject catalog
    path("subjects/", views.subject_list, name="subject_list"),
    path("subjects/new/", views.subject_create, name="subject_create"),
    path("subjects/<int:pk>/edit/", views.subject_edit, name="subject_edit"),
    path("subjects/<int:pk>/delete/", views.subject_delete, name="subject_delete"),
    # Student: profile data used for matching
    path("my-subjects/", views.my_subjects, name="my_subjects"),
    path("my-subjects/<int:pk>/remove/", views.my_subject_remove, name="my_subject_remove"),
    path("availability/", views.availability_list, name="availability_list"),
    path("availability/<int:pk>/edit/", views.availability_edit, name="availability_edit"),
    path("availability/<int:pk>/delete/", views.availability_delete, name="availability_delete"),
    path("preferences/", views.preferences, name="preferences"),
    # Student: find partners, send and manage requests
    path("partners/find/", views.find_partners, name="find_partners"),
    path("partners/", views.my_partners, name="my_partners"),
    path("requests/", views.my_requests, name="my_requests"),
    path("requests/new/<int:receiver_id>/", views.request_create, name="request_create"),
    path("requests/<int:pk>/respond/", views.request_respond, name="request_respond"),
    path("requests/<int:pk>/cancel/", views.request_cancel, name="request_cancel"),
    path("requests/<int:pk>/delete/", views.request_delete, name="request_delete"),
    # Administrator: read-only overview of all requests
    path("admin/requests/", views.admin_requests, name="admin_requests"),
]
