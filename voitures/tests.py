"""Tests des parcours métier unifiés, sans réseau Ethereum externe."""
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from gestionUtilisateur.blockchain import keccak256
from gestionUtilisateur.models import (
    AutorisationPartage, EvenementVehicule, TransfertVehicule, Utilisateur, Voiture,
)
from gestionUtilisateur.views import _address_topic, _mot_abi, _vin_hash
from .models import JournalVoiture
from .roles import a_acces, accessibles, droits

CONTRAT = '0x' + 'c0' * 20
DEPLOIEMENT = '0x' + 'ef' * 32


@override_settings(
    BLOCKCHAIN_CONTRACT_ADDRESS=CONTRAT,
    BLOCKCHAIN_CHAIN_ID='31337',
    BLOCKCHAIN_DEPLOYMENT_ID=DEPLOIEMENT,
)
class BaseMetier(TestCase):
    def setUp(self):
        self.owner = Utilisateur.objects.create_user(username='proprio', password='testPass-123', email='proprio@test.org',
            role=Utilisateur.Role.PROPRIETAIRE, adresse_blockchain='0x'+'1'*40, portefeuille_verifie=True,
            chain_id=31337)
        self.buyer = Utilisateur.objects.create_user(username='acheteur', password='testPass-123', email='acheteur@test.org',
            role=Utilisateur.Role.ACHETEUR_POTENTIEL)
        self.next_owner = Utilisateur.objects.create_user(username='nouveau', password='testPass-123', email='nouveau@test.org',
            role=Utilisateur.Role.PROPRIETAIRE, adresse_blockchain='0x'+'2'*40, portefeuille_verifie=True,
            chain_id=31337)
        self.admin = Utilisateur.objects.create_superuser(username='root', password='testPass-123', email='admin@test.org')
        self.car = Voiture.objects.create(vin='VF123456789012345', marque='Renault', modele='Clio', annee=2024,
            prix=50000, kilometrage=20000, proprietaire=self.owner,
            empreinte_identite='a'*64, transaction_creation='0x'+'f'*64,
            chain_id=31337, certifie_sur_chaine=True)
        self.brouillon = Voiture.objects.create(vin='VF123456789099999', marque='Peugeot', modele='208', annee=2023,
            prix=0, kilometrage=100, proprietaire=self.owner, certifie_sur_chaine=False)

    def garage(self, username='garage'):
        return Utilisateur.objects.create_user(username=username, email=f'{username}@test.org', password='testPass-123',
            role=Utilisateur.Role.GARAGE_AGREE, adresse_blockchain='0x'+'3'*40, portefeuille_verifie=True,
            chain_id=31337, role_blockchain_id=2, transaction_role='0x'+'c'*64,
            adresse_contrat_role=CONTRAT, deploiement_role=DEPLOIEMENT)


class TestsAcces(BaseMetier):
    def test_certifie_visible_par_professionnels_brouillon_prive(self):
        # Un passeport certifié est consultable par les professionnels ; un brouillon reste privé.
        garage = self.garage()
        self.assertTrue(accessibles(self.owner).filter(pk=self.brouillon.pk).exists())
        self.assertTrue(accessibles(garage).filter(pk=self.car.pk).exists())
        self.assertFalse(accessibles(garage).filter(pk=self.brouillon.pk).exists())
        self.client.force_login(garage)
        self.assertEqual(self.client.get(reverse('voitures:detail', args=[self.car.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('voitures:detail', args=[self.brouillon.pk])).status_code, 404)

    def test_particulier_voit_seulement_avec_partage_valide(self):
        # Acheteur ou autre propriétaire : rien sans partage, accès pendant le partage, plus rien après.
        for compte in (self.buyer, self.next_owner):
            self.assertFalse(accessibles(compte).filter(pk=self.car.pk).exists())
        self.client.force_login(self.buyer)
        url = reverse('voitures:detail', args=[self.car.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        partage = AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer, autorise_par=self.owner,
                                                     expire_le=timezone.now() + timedelta(days=1))
        self.assertEqual(self.client.get(url).status_code, 200)
        partage.expire_le = timezone.now() - timedelta(seconds=1)
        partage.save(update_fields=['expire_le'])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_partage_temporaire_expiration(self):
        self.client.force_login(self.owner)
        url = reverse('voitures:partager', args=[self.car.pk])
        self.assertEqual(self.client.post(url, {'beneficiaire': self.buyer.pk, 'duree': 7}).status_code, 302)
        partage = AutorisationPartage.objects.get(voiture=self.car, acheteur=self.buyer)
        self.assertTrue(partage.active)
        self.assertTrue(a_acces(self.buyer, self.car))
        self.client.force_login(self.buyer)
        historique = reverse('gestionUtilisateur:vehicle_history', args=[self.car.pk])
        self.assertEqual(self.client.get(historique).status_code, 200)
        partage.expire_le = timezone.now() - timedelta(seconds=1)
        partage.save(update_fields=['expire_le'])
        self.assertFalse(a_acces(self.buyer, self.car))
        # Un partage expiré ne donne plus accès à l'historique privé.
        self.assertEqual(self.client.get(historique).status_code, 403)

    def test_ancien_ecran_de_partage_est_temporaire(self):
        self.client.force_login(self.owner)
        url = reverse('gestionUtilisateur:passport_share', args=[self.car.pk])
        self.client.post(url, {'acheteur': self.buyer.pk, 'action': 'grant', 'duree': 5})
        partage = AutorisationPartage.objects.get(voiture=self.car, acheteur=self.buyer)
        self.assertIsNotNone(partage.expire_le)
        self.assertLess(partage.expire_le, timezone.now() + timedelta(days=6))

    def test_revoquer_partage(self):
        partage = AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer,
            autorise_par=self.owner, expire_le=timezone.now()+timedelta(days=1))
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(reverse('voitures:revoquer', args=[self.car.pk, partage.pk])).status_code, 302)
        partage.refresh_from_db()
        self.assertFalse(partage.active)
        self.assertTrue(JournalVoiture.objects.filter(voiture=self.car, action='partage').exists())

    def test_qr_stable_et_prive(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('voitures:qr_image', args=[self.car.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('voitures:ouvrir_qr', args=[self.brouillon.identifiant_qr])).status_code, 404)
        self.client.logout()
        # Sans connexion, le QR redirige vers la page de connexion.
        self.assertEqual(self.client.get(reverse('voitures:ouvrir_qr', args=[self.car.identifiant_qr])).status_code, 302)

    def test_modification_complementaire_ne_change_pas_preuve(self):
        self.client.force_login(self.owner)
        url = reverse('voitures:modifier', args=[self.car.pk])
        res = self.client.post(url, {'immatriculation': '123-A-45', 'couleur': 'Rouge', 'carburant':'diesel',
            'motorisation':'1.5', 'description':'Fiche mise à jour', 'image_url':'', 'premiere_circulation':'2024-01-01'})
        self.assertEqual(res.status_code, 302)
        self.car.refresh_from_db()
        self.assertEqual(self.car.immatriculation, '123-A-45')
        self.assertEqual(self.car.empreinte_identite, 'a'*64)
        self.assertTrue(self.car.journal.filter(action='fiche').exists())

    def test_acheteur_ne_modifie_pas(self):
        AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer,
            autorise_par=self.owner, expire_le=timezone.now()+timedelta(days=7))
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('voitures:modifier', args=[self.car.pk])).status_code, 403)

    def test_validation_administrative_exige_completude(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('voitures:statut', args=[self.car.pk]), {'action':'valider'})
        self.assertEqual(response.status_code, 302)
        self.car.refresh_from_db()
        self.assertEqual(self.car.dossier_statut, 'brouillon')

    def test_archivage_restauration(self):
        self.client.force_login(self.admin)
        url = reverse('voitures:statut', args=[self.car.pk])
        self.client.post(url, {'action':'archiver'})
        self.car.refresh_from_db()
        self.assertEqual(self.car.dossier_statut, 'archive')
        self.assertEqual(self.client.get(reverse('voitures:modifier', args=[self.car.pk])).status_code, 403)
        self.client.post(url, {'action':'restaurer'})
        self.car.refresh_from_db()
        self.assertEqual(self.car.dossier_statut, 'brouillon')


class TestsCession(BaseMetier):
    def setUp(self):
        super().setUp()
        self.transfert = TransfertVehicule.objects.create(
            voiture=self.car, ancien_proprietaire=self.owner, nouveau_proprietaire=self.next_owner,
            empreinte_acte_cession='d'*64, empreinte_globale_apres='e'*64,
            transaction_demande='0x'+'a'*64, expiration=timezone.now()+timedelta(days=7))

    def recu_acceptation(self):
        topic = '0x' + keccak256(b'EvenementAjoute(bytes32,uint256,uint8,address)').hex()
        return {'status': '0x1', 'to': CONTRAT, 'logs': [{
            'address': CONTRAT,
            'topics': [topic, '0x' + _vin_hash(self.car.vin).hex(), '0x' + _mot_abi(1),
                       '0x' + _address_topic(self.next_owner.adresse_blockchain).hex()],
            'data': '0x' + _mot_abi(6),
        }]}

    def test_ancienne_url_du_parc_redirige_vers_le_parcours_unique(self):
        self.client.force_login(self.owner)
        res = self.client.get(reverse('voitures:preparer_transfert', args=[self.car.pk]))
        self.assertRedirects(res, reverse('gestionUtilisateur:transfer_request', args=[self.car.pk]),
                             fetch_redirect_response=False)

    def test_preparation_interdite_a_autre_compte(self):
        self.client.force_login(self.buyer)
        # Sans partage, l'acheteur ne voit même pas le véhicule (404) ; avec partage, il reste refusé (403).
        url = reverse('voitures:preparer_transfert', args=[self.car.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer, autorise_par=self.owner,
                                           expire_le=timezone.now() + timedelta(days=1))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_acceptation_par_nouveau_proprietaire_sans_role(self):
        AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer,
            autorise_par=self.owner, expire_le=timezone.now()+timedelta(days=7))
        self.client.force_login(self.next_owner)
        url = reverse('gestionUtilisateur:transfer_action', args=[self.car.pk, 'accepter'])
        with patch('gestionUtilisateur.views._valider_transaction'), \
             patch('gestionUtilisateur.views.verifier_recu_evenement', return_value=self.recu_acceptation()):
            self.client.post(url, {'transaction_hash': '0x'+'b'*64})
        self.car.refresh_from_db()
        self.transfert.refresh_from_db()
        self.assertEqual(self.transfert.statut, TransfertVehicule.Statut.EFFECTUE)
        self.assertEqual(self.car.proprietaire, self.next_owner)
        self.assertEqual(self.car.empreinte_identite, 'e'*64)
        self.assertFalse(AutorisationPartage.objects.get(voiture=self.car, acheteur=self.buyer).active)
        self.assertTrue(self.car.evenements.filter(type_evenement='cession', confirme_sur_chaine=True).exists())

    def test_preuve_fausse_refusee(self):
        self.client.force_login(self.next_owner)
        url = reverse('gestionUtilisateur:transfer_action', args=[self.car.pk, 'accepter'])
        with patch('gestionUtilisateur.views._valider_transaction', side_effect=ValueError('Preuve fausse')):
            self.client.post(url, {'transaction_hash': '0x'+'b'*64})
        self.transfert.refresh_from_db()
        self.car.refresh_from_db()
        self.assertEqual(self.transfert.statut, TransfertVehicule.Statut.EN_ATTENTE)
        self.assertEqual(self.car.proprietaire, self.owner)

    def test_acheteur_ne_peut_pas_accepter_cession(self):
        self.client.force_login(self.buyer)
        res = self.client.post(reverse('gestionUtilisateur:transfer_action', args=[self.car.pk, 'accepter']),
            {'transaction_hash':'0x'+'a'*64})
        self.assertEqual(res.status_code, 403)

    def test_onglet_cessions_liste_le_transfert(self):
        self.client.force_login(self.owner)
        res = self.client.get(reverse('voitures:detail', args=[self.car.pk]) + '?onglet=transferts')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, self.transfert.transaction_demande)
        self.assertContains(res, reverse('gestionUtilisateur:car_detail', args=[self.car.pk]))


class TestsIntegrationInterfaces(BaseMetier):
    def test_onglets_proprietaire(self):
        self.client.force_login(self.owner)
        url = reverse('voitures:detail', args=[self.car.pk])
        for onglet in ('identite', 'interventions', 'kilometrage', 'preuves', 'documents', 'historique', 'partages', 'transferts'):
            with self.subTest(onglet=onglet):
                reponse = self.client.get(url + '?onglet=' + onglet)
                self.assertEqual(reponse.status_code, 200)
                self.assertContains(reponse, 'Renault')

    def test_description_privee_cachee_acheteur(self):
        self.car.description = 'DETAIL_CONFIDENTIEL_123'
        self.car.save(update_fields=['description'])
        AutorisationPartage.objects.create(voiture=self.car, acheteur=self.buyer,
            autorise_par=self.owner, expire_le=timezone.now()+timedelta(days=7))
        self.client.force_login(self.buyer)
        detail = self.client.get(reverse('voitures:detail', args=[self.car.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, 'DETAIL_CONFIDENTIEL_123')
        self.assertEqual(self.client.get(reverse('voitures:detail', args=[self.car.pk])+'?onglet=historique').status_code,403)

    def test_garage_agree_declare_sans_partage(self):
        garage = self.garage()
        self.client.force_login(garage)
        url = reverse('gestionUtilisateur:event_create', args=[self.car.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertTrue(droits(garage, self.car)['can_declare'])
        self.assertTrue(droits(garage, self.car)['can_km'])
        garage.role_valide = False
        garage.save(update_fields=['role_valide'])
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_centre_et_assureur_declarent_sans_partage_sans_modifier_la_fiche(self):
        for i, (role, role_id) in enumerate(((Utilisateur.Role.CENTRE_CONTROLE, 4), (Utilisateur.Role.ASSUREUR, 3))):
            pro = Utilisateur.objects.create_user(username=f'pro{i}', email=f'pro{i}@test.org', password='testPass-123',
                role=role, adresse_blockchain='0x'+str(5+i)*40, portefeuille_verifie=True,
                chain_id=31337, role_blockchain_id=role_id, transaction_role='0x'+'d'*64,
                adresse_contrat_role=CONTRAT, deploiement_role=DEPLOIEMENT)
            self.client.force_login(pro)
            url = reverse('gestionUtilisateur:event_create', args=[self.car.pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertTrue(droits(pro, self.car)['can_declare'])
            self.assertFalse(droits(pro, self.car)['can_edit'])
            pro.role_valide = False
            pro.save(update_fields=['role_valide'])
            self.assertFalse(droits(pro, self.car)['can_declare'])

    def test_centre_controle_sans_releve_kilometrique(self):
        centre = Utilisateur.objects.create_user(username='centre', email='centre@test.org', password='testPass-123',
            role=Utilisateur.Role.CENTRE_CONTROLE, adresse_blockchain='0x'+'4'*40, portefeuille_verifie=True,
            chain_id=31337, role_blockchain_id=4, transaction_role='0x'+'c'*64,
            adresse_contrat_role=CONTRAT, deploiement_role=DEPLOIEMENT)
        AutorisationPartage.objects.create(voiture=self.car, acheteur=centre, autorise_par=self.owner,
            expire_le=timezone.now()+timedelta(days=7))
        self.assertFalse(droits(centre, self.car)['can_km'])
        self.assertTrue(droits(centre, self.car)['can_declare'])

    def test_preuve_refusee_sans_acces(self):
        ev = EvenementVehicule.objects.create(voiture=self.car, auteur=self.owner,
            type_evenement='kilometrage', kilometrage=25000, kilometrage_chaine=25000,
            description='Texte', empreinte_sha256='c'*64,
            transaction_hash='0x'+'e'*64, empreinte_globale_apres='f'*64, confirme_sur_chaine=True)
        self.client.force_login(self.buyer)
        res = self.client.post(reverse('gestionUtilisateur:api_blockchain_proof'),
            data='{"proof_hash":"'+ev.empreinte_sha256+'","transaction_hash":"'+ev.transaction_hash+'"}',
            content_type='application/json')
        self.assertEqual(res.status_code, 403)

    def test_preuve_detecte_un_justificatif_remplace(self):
        import hashlib
        import shutil
        import tempfile
        from django.core.files.base import ContentFile
        from django.core.files.storage import FileSystemStorage

        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
        facture = b'%PDF-1.4 Facture vidange 189,00 EUR'
        champ = EvenementVehicule._meta.get_field('document_prive')
        with patch.object(champ, 'storage', FileSystemStorage(location=dossier)), \
                patch('gestionUtilisateur.views._valider_recu_evenement', return_value=1):
            ev = EvenementVehicule.objects.create(voiture=self.car, auteur=self.owner,
                type_evenement='kilometrage', kilometrage=25000, kilometrage_chaine=25000,
                empreinte_sha256='c'*64, empreinte_document=hashlib.sha256(facture).hexdigest(),
                index_chaine=1, transaction_hash='0x'+'e'*64, empreinte_globale_apres='f'*64,
                confirme_sur_chaine=True)
            ev.document_prive.save('facture.pdf', ContentFile(facture), save=True)
            self.client.force_login(self.owner)
            url = reverse('gestionUtilisateur:api_blockchain_proof')
            corps = '{"proof_hash":"'+ev.empreinte_sha256+'","transaction_hash":"'+ev.transaction_hash+'"}'

            intact = self.client.post(url, data=corps, content_type='application/json').json()
            self.assertTrue(intact['valid'])
            self.assertTrue(intact['document_verifie'])

            # Le fraudeur remplace le fichier sur le disque, sans toucher à la base.
            with open(ev.document_prive.path, 'wb') as fichier:
                fichier.write(facture.replace(b'189,00', b'89,00'))
            fraude = self.client.post(url, data=corps, content_type='application/json').json()
            self.assertFalse(fraude['valid'])
            self.assertIn('Fraude détectée', fraude['error'])
