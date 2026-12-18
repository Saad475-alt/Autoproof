from django.test import TestCase
from django.urls import reverse

from gestionUtilisateur.models import AutorisationPartage, Utilisateur, Voiture


class RapportVehiculeTests(TestCase):
    def setUp(self):
        self.owner = Utilisateur.objects.create_user(
            username="proprio", password="testPass-123", email="proprio@test.org",
            role=Utilisateur.Role.PROPRIETAIRE)
        self.autre = Utilisateur.objects.create_user(
            username="acheteur", password="testPass-123", email="acheteur@test.org",
            role=Utilisateur.Role.ACHETEUR_POTENTIEL)
        self.car = Voiture.objects.create(
            vin="VF123456789012345", marque="Renault", modele="Clio", annee=2024,
            prix=50000, kilometrage=20000, proprietaire=self.owner,
            empreinte_identite="a" * 64, chain_id=31337, certifie_sur_chaine=True)
        self.url = reverse("rapports:vehicule_pdf", args=[self.car.pk])

    def test_proprietaire_telecharge_un_pdf(self):
        self.client.force_login(self.owner)
        reponse = self.client.get(self.url)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse["Content-Type"], "application/pdf")
        self.assertTrue(reponse.content.startswith(b"%PDF"))

    def test_professionnel_telecharge_un_passeport_certifie(self):
        garage = Utilisateur.objects.create_user(
            username="garage", password="testPass-123", email="garage@test.org",
            role=Utilisateur.Role.GARAGE_AGREE)
        self.client.force_login(garage)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_acheteur_refuse_sans_partage_puis_autorise(self):
        self.client.force_login(self.autre)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        AutorisationPartage.objects.create(voiture=self.car, acheteur=self.autre, autorise_par=self.owner)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_visiteur_non_connecte_redirige(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
