from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

app_name = "gestionUtilisateur"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("mon-profil/", views.modifier_profil, name="profile"),
    path("mon-profil/portefeuille/nonce/", views.wallet_challenge, name="wallet_challenge"),
    path("mon-profil/portefeuille/verifier/", views.verifier_portefeuille, name="wallet_verify"),
    path(
        "mot-de-passe/",
        auth_views.PasswordChangeView.as_view(
            template_name="gestionUtilisateur/password_change.html",
            success_url=reverse_lazy("gestionUtilisateur:profile"),
        ),
        name="password_change",
    ),
    path("voitures/", views.catalogue_voitures, name="car_list"),
    path("voitures/<int:pk>/", views.detail_voiture, name="car_detail"),
    path("mes-vehicules/", views.mes_vehicules, name="my_vehicles"),
    path("voitures/ajouter/", views.creer_voiture, name="vehicle_create"),
    path("voitures/<int:pk>/transfert/demander/", views.demander_transfert_vehicule, name="transfer_request"),
    path("voitures/<int:pk>/transfert/<str:action>/", views.action_transfert_vehicule, name="transfer_action"),
    path("voitures/<int:pk>/evenement/", views.ajouter_evenement_vehicule, name="event_create"),
    path("evenements/<int:pk>/document/", views.document_evenement_prive, name="event_document"),
    path("voitures/<int:pk>/partager/", views.partager_passeport, name="passport_share"),
    path("voitures/<int:pk>/historique/", views.historique_vehicule, name="vehicle_history"),
    path("voitures/<int:pk>/qr/", views.qr_passeport, name="vehicle_qr"),
    path("api/vehicles/<str:vin>/mileage/", views.api_kilometrage, name="api_mileage"),
    path("api/blockchain/proof/", views.api_preuve_blockchain, name="api_blockchain_proof"),
    path("gestion-utilisateurs/", views.gestion_utilisateurs, name="user_management"),
    path("demandes-inscription/", views.demandes_inscription, name="registration_requests"),
    path("demandes-inscription/<int:pk>/decision/", views.decider_inscription, name="registration_decision"),
    path("organisations/<int:pk>/justificatif/", views.justificatif_organisation_prive, name="private_organization_document"),
    path("utilisateurs/<int:pk>/justificatif-rattachement/", views.justificatif_rattachement_prive, name="private_affiliation_document"),
    path("gestion-utilisateurs/ajouter/", views.creer_utilisateur, name="user_create"),
    path("gestion-utilisateurs/<int:pk>/modifier/", views.modifier_utilisateur, name="user_edit"),
    path("gestion-utilisateurs/<int:pk>/synchroniser-role/", views.synchroniser_role_blockchain, name="role_sync"),
    path("gestion-utilisateurs/publier-roles-en-lot/", views.publier_roles_en_lot, name="role_batch_publish"),
    path("gestion-organisations/", views.gestion_organisations, name="organization_management"),
    path("gestion-organisations/<int:pk>/verifier/", views.verifier_organisation_blockchain, name="organization_verify"),
    path(
        "connexion/",
        auth_views.LoginView.as_view(template_name="gestionUtilisateur/login.html"),
        name="login",
    ),
    path("inscription/", views.inscription_utilisateur, name="register"),
    path("inscription/acheteur/", views.inscription_acheteur, name="buyer_register"),
    path("deconnexion/", auth_views.LogoutView.as_view(), name="logout"),
]
