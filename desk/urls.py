from django.urls import path

from . import views

urlpatterns = [
    path("", views.home),
    path("healthz", views.health),
    path("oauth/callback", views.callback),
    path("api/<str:path>", views.api),
]
