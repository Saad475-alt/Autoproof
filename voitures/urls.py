from django.urls import path
from . import views

app_name = 'voitures'
urlpatterns = [
    path('', views.liste, name='liste'),
    path('diagnostic/', views.diagnostic, name='diagnostic'),
    path('explorateur/', views.explorateur, name='explorateur'),
    path('passeport/<uuid:identifiant>/', views.ouvrir_qr, name='ouvrir_qr'),
    path('<int:pk>/', views.detail, name='detail'),
    path('<int:pk>/completer/', views.modifier, name='modifier'),
    path('<int:pk>/associer-proprietaire/', views.associer_proprietaire_initial, name='associer_proprietaire'),
    path('<int:pk>/restaurer-blockchain/', views.restaurer_passeport_blockchain, name='restaurer_blockchain'),
    path('<int:pk>/statut/', views.statut, name='statut'),
    path('<int:pk>/partager/', views.partager, name='partager'),
    path('<int:pk>/partage/<int:partage_pk>/revoquer/', views.revoquer, name='revoquer'),
    path('<int:pk>/qr.png', views.image_qr, name='qr_image'),
    path('<int:pk>/cession/', views.preparer_transfert, name='preparer_transfert'),
]
