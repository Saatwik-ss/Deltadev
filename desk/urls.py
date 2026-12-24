from django.urls import path

from . import research_api, views

urlpatterns = [
    path("", views.home),
    path("readyz", views.ready),
    path("healthz", views.health),
    path("oauth/callback", views.callback),
    path("api/lab/<str:action>", research_api.dispatch),
    path("charts/plotly.js", research_api.plotly_js),
    path("charts/frame", research_api.chart_frame),
    path("api/<str:path>", views.api),
]
