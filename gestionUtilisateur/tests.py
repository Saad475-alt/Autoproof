import json
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from .blockchain import keccak256
from .forms import DemandeTransfertVehiculeForm
from .models import Organisation, Utilisateur, Voiture
from .views import (
    _address_topic,
    _calldata,
    _calldata_roles_en_lot,
    _empreinte,
    _mot_abi,
    _portefeuille_habilite,
    _vin_hash,
)

CONTRAT = "0x" + "c0" * 20
ADMIN_WALLET = "0x" + "ad" * 20
CHAIN_ID = 31337
DEPLOYMENT_ID = "0x" + "ef" * 32
TX = "0x" + "ab" * 32


def adresse(n):
    return "0x" + f"{n:040x}"


def recu(emetteur, logs):
    return {
        "status": "0x1",
        "from": emetteur,
        "to": CONTRAT,
        "logs": [
            {"address": CONTRAT, "topics": topics, "data": data} for topics, data in logs
        ],
    }


def transaction_evm(emetteur, calldata):
    return {"from": emetteur, "to": CONTRAT, "input": calldata}


@override_settings(
    BLOCKCHAIN_CONTRACT_ADDRESS=CONTRAT,
    BLOCKCHAIN_ADMIN_ADDRESS=ADMIN_WALLET,
    BLOCKCHAIN_CHAIN_ID=str(CHAIN_ID),
    BLOCKCHAIN_DEPLOYMENT_ID=DEPLOYMENT_ID,
)
class BaseBlockchainTestCase(TestCase):
    compteur = 0

    def creer_compte(self, role, *, wallet=True, chain_id=CHAIN_ID, organisation=None,
                     role_blockchain_id=0, **extra):
        BaseBlockchainTestCase.compteur += 1
        n = BaseBlockchainTestCase.compteur
        valeurs = dict(
            username=f"u{n}", email=f"u{n}@example.test", role=role,
            role_valide=True, is_active=True, organisation=organisation,
            portefeuille_verifie=wallet,
            adresse_blockchain=adresse(1000 + n) if wallet else "",
            chain_id=chain_id if wallet else None,
            role_blockchain_id=role_blockchain_id,
            transaction_role=TX if role_blockchain_id else "",
            adresse_contrat_role=CONTRAT if role_blockchain_id else "",
            deploiement_role=DEPLOYMENT_ID if role_blockchain_id else "",
        )
        valeurs.update(extra)
        compte = Utilisateur(**valeurs)
        compte.set_password("motdepasse-test")
        compte.save()
        return compte

    def organisation(self, type_, verifiee=True):
        return Organisation.objects.create(
            nom=f"Org {type_} {Organisation.objects.count()}", type=type_,
            empreinte_justificatif="0" * 64,
            statut=Organisation.Statut.VERIFIEE if verifiee else Organisation.Statut.EN_ATTENTE,
        )

    def setUp(self):
        self.admin = self.creer_compte(
            Utilisateur.Role.ADMINISTRATEUR, adresse_blockchain=ADMIN_WALLET,
        )


class ProprietaireSansRoleTests(BaseBlockchainTestCase):
    def test_proprietaire_habilite_avec_portefeuille_seul(self):
        proprietaire = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        self.assertEqual(proprietaire.role_blockchain_id, 0)
        self.assertIsNone(proprietaire.role_evm_id)
        self.assertTrue(_portefeuille_habilite(proprietaire))

    def test_proprietaire_sans_portefeuille_non_habilite(self):
        self.assertFalse(_portefeuille_habilite(self.creer_compte(Utilisateur.Role.PROPRIETAIRE, wallet=False)))

    def test_ancien_role_proprietaire_ne_propose_plus_de_publication(self):
        self.creer_compte(Utilisateur.Role.PROPRIETAIRE, role_blockchain_id=1)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("gestionUtilisateur:user_management"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Portefeuille verifie : aucun role a publier")
        self.assertNotContains(response, 'class="sync-role"')

    def test_proprietaire_avec_ancien_role_peut_lier_un_nouveau_portefeuille(self):
        proprietaire = self.creer_compte(
            Utilisateur.Role.PROPRIETAIRE, role_blockchain_id=1,
        )
        nouvelle_adresse = adresse(987654)
        self.client.force_login(proprietaire)
        challenge = self.client.get(reverse("gestionUtilisateur:wallet_challenge"))
        self.assertEqual(challenge.status_code, 200)

        with mock.patch(
            "gestionUtilisateur.views.recover_personal_signer",
            return_value=nouvelle_adresse,
        ):
            response = self.client.post(
                reverse("gestionUtilisateur:wallet_verify"),
                json.dumps({
                    "address": nouvelle_adresse,
                    "signature": "0xsignature-test",
                    "chain_id": CHAIN_ID,
                }),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200, response.content)
        proprietaire.refresh_from_db()
        self.assertEqual(proprietaire.adresse_blockchain, nouvelle_adresse)
        self.assertEqual(proprietaire.role_blockchain_id, 0)
        self.assertEqual(proprietaire.transaction_role, "")
        self.assertEqual(proprietaire.deploiement_role, "")

    def test_organisation_doit_avoir_son_role_publie(self):
        garage = self.creer_compte(Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"))
        self.assertFalse(_portefeuille_habilite(garage))
        garage.role_blockchain_id = 2
        garage.transaction_role = TX
        garage.adresse_contrat_role = CONTRAT
        garage.deploiement_role = DEPLOYMENT_ID
        self.assertTrue(_portefeuille_habilite(garage))

    def test_role_publie_sur_un_ancien_contrat_n_habilite_plus_le_compte(self):
        garage = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE,
            organisation=self.organisation("garage"),
            role_blockchain_id=2,
            deploiement_role="0x" + "dd" * 32,
        )
        self.assertFalse(_portefeuille_habilite(garage))

    def test_transfert_vers_proprietaire_sans_role(self):
        vendeur = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        acheteur = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        autre_reseau = self.creer_compte(Utilisateur.Role.PROPRIETAIRE, chain_id=1)
        form = DemandeTransfertVehiculeForm(proprietaire=vendeur)
        choix = set(form.fields["nouveau_proprietaire"].queryset)
        self.assertIn(acheteur, choix)
        self.assertNotIn(autre_reseau, choix)
        self.assertNotIn(vendeur, choix)

    def test_synchronisation_refuse_le_role_proprietaire(self):
        proprietaire = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("gestionUtilisateur:role_sync", args=[proprietaire.pk]),
            json.dumps({"transaction_hash": TX, "role_id": 1, "active": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("proprietaires", response.json()["error"])


class CreerVoitureTests(BaseBlockchainTestCase):
    def setUp(self):
        super().setUp()
        self.constructeur = self.creer_compte(
            Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR,
            organisation=self.organisation("constructeur"), role_blockchain_id=5,
        )
        self.proprietaire = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        self.url = reverse("gestionUtilisateur:vehicle_create")

    def donnees(self, **extra):
        valeurs = {
            "vin": "VF1ABCDEFGH123456", "marque": "Renault", "modele": "Clio",
            "annee": 2024, "prix": "150000", "kilometrage": 12,
            "description": "", "image_url": "",
            "proprietaire": self.proprietaire.pk, "transaction_hash": TX,
        }
        valeurs.update(extra)
        return valeurs

    def simuler_chaine(self, emetteur, donnees):
        vin = donnees["vin"]
        metadonnees = _empreinte({
            "annee": donnees["annee"], "kilometrage": donnees["kilometrage"],
            "marque": donnees["marque"], "modele": donnees["modele"], "vin": vin,
        })
        if donnees.get("proprietaire"):
            adresse_proprietaire = Utilisateur.objects.get(pk=donnees["proprietaire"]).adresse_blockchain
        else:
            adresse_proprietaire = "0x" + "0" * 40
        topics = [
            "0x" + keccak256(b"PasseportEnregistre(bytes32,address,bytes32)").hex(),
            "0x" + _vin_hash(vin).hex(),
            "0x" + _address_topic(adresse_proprietaire).hex(),
        ]
        calldata = _calldata(
            "a1c1f4aa", _vin_hash(vin).hex(), adresse_proprietaire,
            metadonnees.hex(), donnees["kilometrage"],
        )
        return (
            mock.patch("gestionUtilisateur.blockchain.get_transaction_receipt",
                       return_value=recu(emetteur.adresse_blockchain, [(topics, "0x" + metadonnees.hex())])),
            mock.patch("gestionUtilisateur.views.get_transaction",
                       return_value=transaction_evm(emetteur.adresse_blockchain, calldata)),
        )

    def test_liste_des_proprietaires_sans_role_publie(self):
        sans_portefeuille = self.creer_compte(Utilisateur.Role.PROPRIETAIRE, wallet=False)
        autre_reseau = self.creer_compte(Utilisateur.Role.PROPRIETAIRE, chain_id=1)
        non_valide = self.creer_compte(Utilisateur.Role.PROPRIETAIRE, role_valide=False)
        garage = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"),
            role_blockchain_id=2,
        )
        # Seul le garage (import d'un véhicule en circulation) choisit un propriétaire.
        self.client.force_login(garage)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        choix = set(response.context["form"].fields["proprietaire"].queryset)
        self.assertEqual(choix, {self.proprietaire})
        self.assertNotIn(sans_portefeuille, choix)
        self.assertNotIn(autre_reseau, choix)
        self.assertNotIn(non_valide, choix)

    def test_constructeur_cree_sans_proprietaire(self):
        donnees = self.donnees(proprietaire="")
        patch_recu, patch_tx = self.simuler_chaine(self.constructeur, donnees)
        self.client.force_login(self.constructeur)
        with patch_recu, patch_tx:
            response = self.client.post(self.url, donnees)
        voiture = Voiture.objects.get(vin="VF1ABCDEFGH123456")
        self.assertRedirects(response, voiture.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(voiture.certifie_sur_chaine)
        self.assertIsNone(voiture.proprietaire)
        self.assertEqual(voiture.enregistre_par, self.constructeur)
        self.assertEqual(voiture.chain_id, CHAIN_ID)
        self.assertTrue(voiture.releves.filter(valeur=12).exists())

    def test_centre_controle_ne_peut_pas_importer(self):
        centre = self.creer_compte(
            Utilisateur.Role.CENTRE_CONTROLE, organisation=self.organisation("controle"),
            role_blockchain_id=4,
        )
        self.client.force_login(centre)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        tableau = self.client.get(reverse("gestionUtilisateur:dashboard"))
        self.assertNotEqual(tableau.context["action_url"], self.url)

    def test_garage_agree_peut_importer_un_vehicule_existant(self):
        garage = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"),
            role_blockchain_id=2,
        )
        donnees = self.donnees(vin="WVWZZZ1JZXW000001", kilometrage=145000, annee=2012)
        patch_recu, patch_tx = self.simuler_chaine(garage, donnees)
        self.client.force_login(garage)
        with patch_recu, patch_tx:
            self.client.post(self.url, donnees)
        self.assertTrue(Voiture.objects.filter(vin="WVWZZZ1JZXW000001", certifie_sur_chaine=True).exists())

    def test_transaction_d_un_autre_portefeuille_refusee(self):
        donnees = self.donnees()
        patch_recu, patch_tx = self.simuler_chaine(self.proprietaire, donnees)
        self.client.force_login(self.constructeur)
        with patch_recu, patch_tx:
            response = self.client.post(self.url, donnees)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Voiture.objects.exists())

    def test_proprietaire_d_un_autre_reseau_refuse(self):
        autre = self.creer_compte(Utilisateur.Role.PROPRIETAIRE, chain_id=1)
        self.client.force_login(self.constructeur)
        response = self.client.post(self.url, self.donnees(proprietaire=autre.pk))
        self.assertEqual(response.status_code, 200)
        self.assertIn("proprietaire", response.context["form"].errors)
        self.assertFalse(Voiture.objects.exists())

    def test_roles_non_autorises(self):
        assureur = self.creer_compte(
            Utilisateur.Role.ASSUREUR, organisation=self.organisation("assureur"),
            role_blockchain_id=3,
        )
        for compte in (self.proprietaire, assureur, self.admin):
            self.client.force_login(compte)
            self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_role_non_publie_redirige(self):
        constructeur = self.creer_compte(
            Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR,
            organisation=self.organisation("constructeur"),
        )
        self.client.force_login(constructeur)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("gestionUtilisateur:dashboard"), fetch_redirect_response=False)


class PublicationRolesEnLotTests(BaseBlockchainTestCase):
    def setUp(self):
        super().setUp()
        self.garage = self.creer_compte(Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"))
        self.controle = self.creer_compte(Utilisateur.Role.CENTRE_CONTROLE, organisation=self.organisation("controle"))
        self.assureur = self.creer_compte(Utilisateur.Role.ASSUREUR, organisation=self.organisation("assureur"))
        self.constructeur = self.creer_compte(
            Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR, organisation=self.organisation("constructeur"),
        )
        # Comptes à exclure du lot
        self.garage_non_verifie = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage", verifiee=False),
        )
        self.garage_sans_portefeuille = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"), wallet=False,
        )
        self.garage_deja_publie = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"), role_blockchain_id=2,
        )
        self.garage_inactif = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("garage"), is_active=False,
        )
        self.garage_mauvais_type = self.creer_compte(
            Utilisateur.Role.GARAGE_AGREE, organisation=self.organisation("assureur"),
        )
        self.proprietaire = self.creer_compte(Utilisateur.Role.PROPRIETAIRE)
        self.attendus = [self.garage, self.controle, self.assureur, self.constructeur]
        self.url = reverse("gestionUtilisateur:role_batch_publish")

    def poster(self, comptes, *, tx_comptes=None, emetteur=ADMIN_WALLET, roles_recu=None):
        tx_comptes = comptes if tx_comptes is None else tx_comptes
        adresses = [c.adresse_blockchain for c in tx_comptes]
        roles = [c.role_evm_id or 1 for c in tx_comptes]
        calldata = _calldata_roles_en_lot(adresses, roles, [True] * len(tx_comptes))
        topic = "0x" + keccak256(b"RoleModifie(address,uint8,bool)").hex()
        logs = [
            ([topic, "0x" + _address_topic(a).hex()], "0x" + _mot_abi(r) + _mot_abi(True))
            for a, r in zip(adresses, roles_recu or roles)
        ]
        with mock.patch("gestionUtilisateur.blockchain.get_transaction_receipt",
                        return_value=recu(emetteur, logs)), \
             mock.patch("gestionUtilisateur.views.get_transaction",
                        return_value=transaction_evm(emetteur, calldata)):
            return self.client.post(
                self.url,
                json.dumps({"transaction_hash": TX, "utilisateurs": [c.pk for c in comptes]}),
                content_type="application/json",
            )

    def test_page_liste_uniquement_les_organisations_verifiees_en_attente(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("gestionUtilisateur:user_management"))
        self.assertEqual(response.status_code, 200)
        lots = response.context["lots_roles_en_attente"]
        self.assertEqual(len(lots), 1)
        self.assertEqual([item["id"] for item in lots[0]], [c.pk for c in self.attendus])
        self.assertEqual([item["role"] for item in lots[0]], [2, 4, 3, 5])
        self.assertContains(response, "Publier tous les rôles en attente")

    def test_decoupage_en_lots_de_50(self):
        for _ in range(51):
            self.creer_compte(Utilisateur.Role.GARAGE_AGREE, organisation=self.garage.organisation)
        self.client.force_login(self.admin)
        lots = self.client.get(reverse("gestionUtilisateur:user_management")).context["lots_roles_en_attente"]
        self.assertEqual([len(lot) for lot in lots], [50, 5])

    def test_role_publie_sur_ancien_contrat_est_repropose_et_mis_a_jour(self):
        # Même adresse EVM, mais nouveau déploiement après redémarrage de Hardhat.
        self.garage_deja_publie.deploiement_role = "0x" + "dd" * 32
        self.garage_deja_publie.save(update_fields=("deploiement_role",))
        self.client.force_login(self.admin)

        response = self.client.get(reverse("gestionUtilisateur:user_management"))
        lots = response.context["lots_roles_en_attente"]
        self.assertIn(self.garage_deja_publie.pk, [item["id"] for lot in lots for item in lot])
        self.assertContains(response, "Role a republier sur le contrat actuel")

        response = self.poster([self.garage_deja_publie])
        self.assertEqual(response.status_code, 200, response.content)
        self.garage_deja_publie.refresh_from_db()
        self.assertEqual(self.garage_deja_publie.adresse_contrat_role, CONTRAT)
        self.assertEqual(self.garage_deja_publie.deploiement_role, DEPLOYMENT_ID)
        self.assertTrue(_portefeuille_habilite(self.garage_deja_publie))

    def test_publication_reussie(self):
        self.client.force_login(self.admin)
        response = self.poster(self.attendus)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["publies"], 4)
        for compte in self.attendus:
            compte.refresh_from_db()
            self.assertEqual(compte.role_blockchain_id, compte.role_evm_id)
            self.assertEqual(compte.transaction_role, TX)
            self.assertEqual(compte.adresse_contrat_role, CONTRAT)
            self.assertEqual(compte.deploiement_role, DEPLOYMENT_ID)
            self.assertTrue(_portefeuille_habilite(compte))

    def test_organisations_non_verifiees_et_autres_exclues(self):
        self.client.force_login(self.admin)
        for exclu in (
            self.garage_non_verifie, self.garage_sans_portefeuille, self.garage_deja_publie,
            self.garage_inactif, self.garage_mauvais_type, self.proprietaire,
        ):
            with self.subTest(compte=exclu.username):
                response = self.poster([self.garage, exclu])
                self.assertEqual(response.status_code, 400)
        self.garage.refresh_from_db()
        self.assertEqual(self.garage.role_blockchain_id, 0)
        self.garage_non_verifie.refresh_from_db()
        self.assertEqual(self.garage_non_verifie.role_blockchain_id, 0)

    def test_acces_refuse_aux_non_administrateurs(self):
        self.client.force_login(self.garage_deja_publie)
        self.assertEqual(self.poster([self.garage]).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_portefeuille_qui_n_administre_pas_le_contrat(self):
        autre_admin = self.creer_compte(Utilisateur.Role.ADMINISTRATEUR)
        self.client.force_login(autre_admin)
        response = self.poster([self.garage], emetteur=autre_admin.adresse_blockchain)
        self.assertEqual(response.status_code, 400)
        self.assertIn("administre le contrat", response.json()["error"])

    def test_transaction_ne_correspondant_pas_au_lot(self):
        self.client.force_login(self.admin)
        response = self.poster([self.garage, self.controle], tx_comptes=[self.garage])
        self.assertEqual(response.status_code, 400)
        self.controle.refresh_from_db()
        self.assertEqual(self.controle.role_blockchain_id, 0)

    def test_evenement_manquant_dans_le_recu(self):
        self.client.force_login(self.admin)
        response = self.poster([self.garage], roles_recu=[3])
        self.assertEqual(response.status_code, 400)

    def test_transaction_signee_par_un_autre_portefeuille(self):
        self.client.force_login(self.admin)
        response = self.poster([self.garage], emetteur=adresse(42))
        self.assertEqual(response.status_code, 400)

    def test_lot_trop_grand_et_doublons(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            self.url, json.dumps({"transaction_hash": TX, "utilisateurs": list(range(1, 52))}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            self.url, json.dumps({"transaction_hash": TX, "utilisateurs": [self.garage.pk] * 2}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
