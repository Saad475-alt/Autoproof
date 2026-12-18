from django.urls import path

from . import views

app_name = "rapports"

urlpatterns = [
    path("vehicules/<int:pk>/pdf/", views.rapport_vehicule_pdf, name="vehicule_pdf"),
]
