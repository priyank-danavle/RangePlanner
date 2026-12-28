from django.urls import path
from django.views.generic import TemplateView

from planner import views

urlpatterns = [
    path("", TemplateView.as_view(template_name="map.html"), name="map"),
    path("api/route/", views.route, name="route"),
    path("api/places/", views.places, name="places"),
]
