from django.urls import path

from . import views

urlpatterns = [
    path("uzytkownicy/", views.user_list, name="user_list"),
    path("uzytkownicy/pula-dw/", views.cc_pool_save, name="cc_pool_save"),
    path("uzytkownicy/nowy/", views.user_new, name="user_new"),
    path("uzytkownicy/<int:pk>/edytuj/", views.user_edit, name="user_edit"),
    path("uzytkownicy/<int:pk>/usun/", views.user_delete, name="user_delete"),
    path("uzytkownicy/<int:pk>/resetuj-kod/", views.user_reset_code, name="user_reset_code"),
]
