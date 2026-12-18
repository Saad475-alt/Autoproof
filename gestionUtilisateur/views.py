import json
import logging
import hashlib
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone as datetime_timezone

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db import IntegrityError
from django.db.models import Exists, OuterRef, Q
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed, JsonResponse
from django.urls import reverse
from django.utils import timezone

from .forms import (
    CreationVoitureForm,
    DemandeTransfertVehiculeForm,
    EvenementVehiculeForm,
    InscriptionUtilisateurForm,
    OrganisationCreationForm,
    PartagePasseportForm,
    ProfilUtilisateurForm,
    UtilisateurCreationForm,
    UtilisateurModificationForm,
)
from .models import (
    ROLES_ORGANISATION, AutorisationPartage, EvenementVehicule, Organisation,
    TransfertVehicule, Utilisateur, Voiture,
)
logger = logging.getLogger(__name__)

from .blockchain import (
    get_transaction,
    get_transaction_receipt,
    keccak256,
    recover_personal_signer,
    verifier_recu_evenement,
    verifier_recu_evenements,
)


# Rôles EVM publiables par l'administrateur (organisations professionnelles).
ROLES_EVM_PUBLIABLES = {2, 3, 4, 5}
# Doit rester égal à la limite codée dans definirRolesEnLot (50) du contrat.
TAILLE_LOT_ROLES = 50
# Comptes autorisés à créer un passeport (mêmes règles que enregistrerVehicule du contrat) :
# constructeur (véhicule neuf) et garage agréé (import d'un véhicule déjà en circulation).
ROLES_ENREGISTREMENT_VEHICULE = {
    Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR,
    Utilisateur.Role.GARAGE_AGREE,
}


def est_administrateur_plateforme(utilisateur):
    """Les superutilisateurs gardent l'accès ; le rôle métier gère les comptes."""
    return utilisateur.is_superuser or (
        utilisateur.is_active
        and utilisateur.role == Utilisateur.Role.ADMINISTRATEUR
    )


def _empreinte(valeur):
    contenu = json.dumps(valeur, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(contenu.encode("utf-8")).digest()


def _vin_hash(vin):
    return hashlib.sha256(vin.strip().upper().encode("ascii")).digest()


def _address_topic(address):
    return bytes.fromhex(address.removeprefix("0x")).rjust(32, b"\0")


def _portefeuille_habilite(utilisateur):
    if not (utilisateur.portefeuille_verifie and utilisateur.adresse_blockchain):
        return False
    if utilisateur.role in {
        Utilisateur.Role.PROPRIETAIRE,
        Utilisateur.Role.ACHETEUR_POTENTIEL,
    } and not utilisateur.is_superuser:
        # Pas de rôle on-chain pour les propriétaires : le contrat contrôle la propriété.
        return bool(utilisateur.role_valide and utilisateur.chain_id)
    role_id = utilisateur.role_evm_id
    contrat = getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", "")
    deploiement = getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "")
    return bool(
        role_id
        and utilisateur.role_blockchain_id == role_id
        and utilisateur.transaction_role
        and contrat
        and utilisateur.adresse_contrat_role.lower() == contrat.lower()
        and utilisateur.deploiement_role.lower() == deploiement.lower()
    )


def _q_partage_valide(utilisateur, prefixe=""):
    """Filtre Q : partage actif et non expiré accordé à `utilisateur`.

    `prefixe` permet de partir d'un autre modèle (ex. "voiture__").
    """
    p = prefixe + "autorisations__"
    return Q(**{p + "acheteur": utilisateur, p + "active": True}) & (
        Q(**{p + "expire_le__isnull": True}) | Q(**{p + "expire_le__gt": timezone.now()})
    )


def _partage_valide(voiture, utilisateur):
    """Vrai si `utilisateur` dispose d'un partage actif et non expiré sur `voiture`."""
    return AutorisationPartage.objects.filter(
        voiture=voiture, acheteur=utilisateur, active=True,
    ).filter(Q(expire_le__isnull=True) | Q(expire_le__gt=timezone.now())).exists()


def _peut_intervenir(utilisateur, voiture):
    """Un professionnel intervient sur un véhicule qu'il a enregistré, ou avec un partage valide du propriétaire.

    Exception : tout garage agréé, centre de contrôle ou assureur (organisation validée)
    intervient sur n'importe quel véhicule certifié, sans partage du propriétaire.
    """
    if (
        utilisateur.role in {
            Utilisateur.Role.GARAGE_AGREE,
            Utilisateur.Role.CENTRE_CONTROLE,
            Utilisateur.Role.ASSUREUR,
        }
        and utilisateur.is_active
        and utilisateur.role_valide
        and voiture.certifie_sur_chaine
    ):
        return True
    return voiture.enregistre_par_id == utilisateur.pk or _partage_valide(voiture, utilisateur)


def _portefeuille_verifie_sur_reseau(utilisateur):
    """Check signer identity; contract role permissions are checked separately."""
    return bool(
        utilisateur.is_active
        and utilisateur.role_valide
        and utilisateur.portefeuille_verifie
        and utilisateur.adresse_blockchain
        and utilisateur.chain_id
    )


def _organisations_en_attente_publication(administrateur):
    """Comptes professionnels prêts à recevoir leur rôle on-chain, par ordre stable."""
    correspondance_type = Q()
    for role, type_organisation in ROLES_ORGANISATION.items():
        correspondance_type |= Q(role=role, organisation__type=type_organisation)
    contrat_courant = getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", "")
    deploiement_courant = getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "")
    return (
        Utilisateur.objects.filter(
            correspondance_type,
            is_active=True,
            is_superuser=False,
            role_valide=True,
            portefeuille_verifie=True,
        )
        .filter(
            Q(role_blockchain_id=0)
            | ~Q(adresse_contrat_role__iexact=contrat_courant)
            | ~Q(deploiement_role__iexact=deploiement_courant)
        )
        .filter(
            chain_id=administrateur.chain_id,
            organisation__statut=Organisation.Statut.VERIFIEE,
        )
        .exclude(adresse_blockchain="")
        .select_related("organisation")
        .order_by("pk")
    )


def _contrat_configure():
    contrat = getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", "")
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", contrat):
        raise RuntimeError("Configurez une adresse EVM valide dans BLOCKCHAIN_CONTRACT_ADDRESS.")
    return contrat


def _mot_abi(value):
    if isinstance(value, int):
        return value.to_bytes(32, "big").hex()
    return str(value).removeprefix("0x").lower().rjust(64, "0")


def _calldata(selector, *values):
    return "0x" + selector + "".join(_mot_abi(value) for value in values)


def _calldata_roles_en_lot(comptes, roles, actifs):
    """Encodage ABI de definirRolesEnLot(address[],uint8[],bool[])."""
    n = len(comptes)
    taille_tableau = 32 * (n + 1)
    mots = [96, 96 + taille_tableau, 96 + 2 * taille_tableau]
    for tableau in (comptes, roles, actifs):
        mots += [n, *tableau]
    return _calldata(_selector("definirRolesEnLot(address[],uint8[],bool[])"), *mots)


def _valider_transaction(tx, signataire, contrat, calldata):
    transaction_evm = get_transaction(tx)
    if not transaction_evm:
        raise ValueError("La transaction est introuvable ou encore en attente.")
    if transaction_evm.get("from", "").lower() != signataire.lower():
        raise ValueError("La transaction doit etre signee par le portefeuille attendu.")
    if transaction_evm.get("to", "").lower() != contrat.lower():
        raise ValueError("La transaction ne cible pas le contrat configure.")
    if transaction_evm.get("input", "").lower() != calldata.lower():
        raise ValueError("Les parametres de la transaction ne correspondent pas aux donnees du formulaire.")


def _valider_recu_creation(tx, voiture, signataire):
    contrat = _contrat_configure()
    metadonnees = _empreinte({
        "annee": voiture.annee,
        "kilometrage": voiture.kilometrage,
        "marque": voiture.marque,
        "modele": voiture.modele,
        "vin": voiture.vin,
    })
    vin_hash = _vin_hash(voiture.vin)
    owner = voiture.proprietaire.adresse_blockchain if voiture.proprietaire_id else "0x" + "0" * 40
    receipt = verifier_recu_evenement(
        tx,
        keccak256(b"PasseportEnregistre(bytes32,address,bytes32)"),
        [vin_hash, _address_topic(owner)],
        "0x" + metadonnees.hex(),
        contrat,
    )
    if receipt.get("from", "").lower() != signataire.adresse_blockchain.lower():
        raise ValueError("La transaction doit etre signee par le portefeuille lie a votre compte.")
    _valider_transaction(
        tx, signataire.adresse_blockchain, contrat,
        _calldata("a1c1f4aa", vin_hash.hex(), owner, metadonnees.hex(), voiture.kilometrage),
    )
    return metadonnees.hex()


def _empreinte_globale_apres(voiture, empreinte_evenement, kilometrage):
    return _empreinte({
        "empreinte_precedente": voiture.empreinte_identite,
        "empreinte_evenement": empreinte_evenement,
        "kilometrage": int(kilometrage),
    }).hex()


def _valider_recu_evenement(
    tx, voiture, auteur, type_id, empreinte, empreinte_document,
    kilometrage, empreinte_globale,
):
    contrat = _contrat_configure()
    vin_hash = _vin_hash(voiture.vin)
    auteur_address = auteur.adresse_blockchain
    km = int(kilometrage or 0)
    doc_hash = empreinte_document or ("00" * 32)
    calldata = _calldata(
        "b7165ec6", vin_hash.hex(), type_id, empreinte, doc_hash, km,
        empreinte_globale,
    )
    receipt = verifier_recu_evenement(
        tx,
        keccak256(b"DonneesVehiculeModifiees(bytes32,bytes32)"),
        [vin_hash],
        "0x" + empreinte_globale,
        contrat,
    )
    _valider_transaction(tx, auteur_address, contrat, calldata)

    event_topic = "0x" + keccak256(
        b"EvenementAjoute(bytes32,uint256,uint8,address)"
    ).hex()
    expected_vehicle = "0x" + vin_hash.hex()
    expected_author = "0x" + _address_topic(auteur_address).hex()
    expected_type = "0x" + _mot_abi(type_id)
    for log in receipt.get("logs", []):
        topics = [topic.lower() for topic in log.get("topics", [])]
        if (
            log.get("address", "").lower() == contrat.lower()
            and len(topics) == 4
            and topics[0] == event_topic.lower()
            and topics[1] == expected_vehicle.lower()
            and topics[3] == expected_author.lower()
            and log.get("data", "0x").lower() == expected_type.lower()
        ):
            return int(topics[2], 16)
    raise ValueError("Evenement attendu absent du recu blockchain.")


def _selector(signature):
    return keccak256(signature.encode("ascii")).hex()[:8]


def _valider_demande_transfert(tx, voiture, ancien, nouveau, empreinte_acte, empreinte_globale):
    contrat = _contrat_configure()
    vin_hash = _vin_hash(voiture.vin)
    selector = _selector("demanderTransfert(bytes32,address,bytes32,bytes32)")
    calldata = _calldata(
        selector, vin_hash.hex(), nouveau.adresse_blockchain,
        empreinte_acte, empreinte_globale,
    )
    _valider_transaction(tx, ancien.adresse_blockchain, contrat, calldata)
    receipt = verifier_recu_evenement(
        tx,
        keccak256(b"TransfertDemande(bytes32,address,address,uint256)"),
        [vin_hash, _address_topic(ancien.adresse_blockchain), _address_topic(nouveau.adresse_blockchain)],
        None,
        contrat,
    )
    event_topic = "0x" + keccak256(
        b"TransfertDemande(bytes32,address,address,uint256)"
    ).hex()
    expected_topics = [
        event_topic.lower(),
        "0x" + vin_hash.hex(),
        "0x" + _address_topic(ancien.adresse_blockchain).hex(),
        "0x" + _address_topic(nouveau.adresse_blockchain).hex(),
    ]
    for log in receipt.get("logs", []):
        if log.get("address", "").lower() != contrat.lower():
            continue
        if [topic.lower() for topic in log.get("topics", [])] != expected_topics:
            continue
        data = log.get("data", "0x").removeprefix("0x")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", data):
            break
        expiration = int(data, 16)
        now = int(time.time())
        if expiration <= now or expiration > now + 8 * 24 * 60 * 60:
            raise ValueError("La date d'expiration du transfert est invalide.")
        return expiration
    raise ValueError("L'evenement de demande de transfert est absent du recu.")


def _valider_acceptation_transfert(tx, transfert):
    voiture = transfert.voiture
    ancien = transfert.ancien_proprietaire
    nouveau = transfert.nouveau_proprietaire
    contrat = _contrat_configure()
    vin_hash = _vin_hash(voiture.vin)
    _valider_transaction(
        tx,
        nouveau.adresse_blockchain,
        contrat,
        _calldata(_selector("accepterTransfert(bytes32)"), vin_hash.hex()),
    )
    receipt = verifier_recu_evenement(
        tx,
        keccak256(b"TransfertEffectue(bytes32,address,address)"),
        [vin_hash, _address_topic(ancien.adresse_blockchain), _address_topic(nouveau.adresse_blockchain)],
        "0x",
        contrat,
    )
    verifier_recu_evenement(
        tx,
        keccak256(b"DonneesVehiculeModifiees(bytes32,bytes32)"),
        [vin_hash],
        "0x" + transfert.empreinte_globale_apres,
        contrat,
    )
    event_topic = "0x" + keccak256(
        b"EvenementAjoute(bytes32,uint256,uint8,address)"
    ).hex()
    expected_id = "0x" + vin_hash.hex()
    expected_author = "0x" + _address_topic(nouveau.adresse_blockchain).hex()
    expected_type = "0x" + _mot_abi(6)
    for log in receipt.get("logs", []):
        topics = [item.lower() for item in log.get("topics", [])]
        if (
            log.get("address", "").lower() == contrat.lower()
            and len(topics) == 4
            and topics[0] == event_topic.lower()
            and topics[1] == expected_id.lower()
            and topics[3] == expected_author.lower()
            and log.get("data", "0x").lower() == expected_type.lower()
        ):
            event_index = int(topics[2], 16)
            empreinte_cession = keccak256(
                vin_hash
                + _address_topic(ancien.adresse_blockchain)
                + _address_topic(nouveau.adresse_blockchain)
                + bytes.fromhex(transfert.empreinte_acte_cession)
            ).hex()
            return event_index, empreinte_cession
    raise ValueError("L'evenement Cession attendu est absent du recu blockchain.")


def _event_type_id(value):
    return {
        EvenementVehicule.Type.CESSION: 6,
        EvenementVehicule.Type.ENTRETIEN: 1,
        EvenementVehicule.Type.REPARATION: 2,
        EvenementVehicule.Type.CONTROLE: 3,
        EvenementVehicule.Type.SINISTRE: 4,
        EvenementVehicule.Type.REMPLACEMENT_PIECE: 5,
        EvenementVehicule.Type.EXPORTATION: 7,
        EvenementVehicule.Type.KILOMETRAGE: 9,
        EvenementVehicule.Type.AUTRE: 9,
    }[value]


@login_required
def dashboard(request):
    utilisateur = request.user
    role = utilisateur.get_role_display()
    administrateur = est_administrateur_plateforme(utilisateur)
    if administrateur:
        role = "Administrateur"

    if administrateur:
        voitures = Voiture.objects.filter(certifie_sur_chaine=True)
        evenements = EvenementVehicule.objects.filter(confirme_sur_chaine=True)
        titre_voitures = "Passeports véhicule"
        description_voitures = "Passeports certifiés enregistrés sur la plateforme."
        titre_evenements = "Activité de la plateforme"
        action_label = "Gérer les utilisateurs"
        action_url = reverse("gestionUtilisateur:user_management")
        valeur_profil = _organisations_en_attente_publication(utilisateur).count()
        libelle_profil = "Organisations vérifiées à publier"
    elif utilisateur.role == Utilisateur.Role.PROPRIETAIRE:
        voitures = Voiture.objects.filter(proprietaire=utilisateur, certifie_sur_chaine=True)
        evenements = EvenementVehicule.objects.filter(
            voiture__proprietaire=utilisateur, confirme_sur_chaine=True
        )
        titre_voitures = "Mes passeports véhicule"
        description_voitures = "Vos véhicules certifiés et leur historique."
        titre_evenements = "Activité de mes véhicules"
        if _portefeuille_verifie_sur_reseau(utilisateur):
            action_label = "Voir mes passeports"
            action_url = reverse("gestionUtilisateur:my_vehicles")
        else:
            action_label = "Lier mon portefeuille"
            action_url = reverse("gestionUtilisateur:profile")
        valeur_profil = "Vérifié" if utilisateur.portefeuille_verifie else "À lier"
        libelle_profil = "Portefeuille blockchain"
    elif utilisateur.role == Utilisateur.Role.ACHETEUR_POTENTIEL:
        voitures = Voiture.objects.filter(certifie_sur_chaine=True).filter(
            Q(proprietaire=utilisateur)
            | _q_partage_valide(utilisateur)
        ).distinct()
        evenements = EvenementVehicule.objects.filter(confirme_sur_chaine=True).filter(
            Q(voiture__proprietaire=utilisateur)
            | _q_partage_valide(utilisateur, "voiture__")
        ).distinct()
        titre_voitures = "Mes véhicules et passeports partagés"
        description_voitures = "Vos véhicules et les passeports que leurs propriétaires vous autorisent à consulter."
        titre_evenements = "Activité de mes véhicules et partages"
        if _portefeuille_verifie_sur_reseau(utilisateur):
            action_label = "Parcourir les voitures"
            action_url = reverse("gestionUtilisateur:car_list")
        else:
            action_label = "Lier mon portefeuille"
            action_url = reverse("gestionUtilisateur:profile")
        transferts_recus = TransfertVehicule.objects.filter(
            nouveau_proprietaire=utilisateur,
            statut=TransfertVehicule.Statut.EN_ATTENTE,
        ).count()
        valeur_profil = transferts_recus
        libelle_profil = "Transferts à accepter"
    else:
        voitures = Voiture.objects.filter(certifie_sur_chaine=True).filter(
            Q(enregistre_par=utilisateur) | Q(evenements__auteur=utilisateur)
        ).distinct()
        evenements = EvenementVehicule.objects.filter(auteur=utilisateur, confirme_sur_chaine=True)
        titre_voitures = "Passeports enregistrés par mon organisation"
        description_voitures = "Les passeports que votre organisation a certifiés."
        titre_evenements = "Mes événements certifiés"
        if utilisateur.portefeuille_verifie and _portefeuille_habilite(utilisateur):
            if utilisateur.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR:
                action_label = "Enregistrer un véhicule neuf"
                action_url = reverse("gestionUtilisateur:vehicle_create")
            elif utilisateur.role == Utilisateur.Role.GARAGE_AGREE:
                action_label = "Importer un véhicule en circulation"
                action_url = reverse("gestionUtilisateur:vehicle_create")
            elif utilisateur.role == Utilisateur.Role.CENTRE_CONTROLE:
                action_label = "Voir les véhicules à contrôler"
                action_url = reverse("voitures:liste")
            else:
                action_label = "Voir les véhicules à assurer"
                action_url = reverse("voitures:liste")
            valeur_profil = "Prêt"
        elif not utilisateur.portefeuille_verifie:
            action_label = "Lier mon portefeuille"
            action_url = reverse("gestionUtilisateur:profile")
            valeur_profil = "À lier"
        else:
            action_label = "Vérifier mon habilitation"
            action_url = reverse("gestionUtilisateur:profile")
            valeur_profil = "En attente"
        libelle_profil = "Accès blockchain"

    voitures = voitures.select_related("proprietaire", "enregistre_par").order_by("-date_ajout")
    evenements = evenements.select_related("voiture", "auteur").order_by("-date_creation")
    if administrateur:
        description_voitures = "Accès de supervision : consultez les passeports et les opérations confirmées."

    return render(
        request,
        "gestionUtilisateur/dashboard.html",
        {
            "utilisateur": utilisateur,
            "role": role,
            "administrateur": administrateur,
            "peut_certifier_vehicule": (
                not utilisateur.is_superuser
                and utilisateur.role in ROLES_ENREGISTREMENT_VEHICULE
                and _portefeuille_habilite(utilisateur)
            ),
            "nombre_passeports": voitures.count(),
            "nombre_evenements": evenements.count(),
            "voitures_tableau": voitures[:4],
            "activites_recentes": evenements[:5],
            "titre_voitures": titre_voitures,
            "description_voitures": description_voitures,
            "titre_evenements": titre_evenements,
            "action_label": action_label,
            "action_url": action_url,
            "valeur_profil": valeur_profil,
            "libelle_profil": libelle_profil,
        },
    )


@login_required
def modifier_profil(request):
    form = ProfilUtilisateurForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Votre profil a été mis à jour.")
        return redirect("gestionUtilisateur:profile")
    return render(
        request,
        "gestionUtilisateur/profile.html",
        {"form": form, "utilisateur": request.user},
    )


@login_required
def wallet_challenge(request):
    nonce = secrets.token_urlsafe(24)
    expire = int(time.time()) + 300
    message = (
        "AutoProof — liaison de portefeuille EVM\n"
        f"Identifiant pseudonyme : {request.user.identifiant_pseudonyme}\n"
        f"Nonce : {nonce}\nExpiration : {expire}"
    )
    request.session["wallet_challenge"] = {"message": message, "expire": expire}
    return JsonResponse({"message": message})


@login_required
def verifier_portefeuille(request):
    if request.method != "POST":
        return JsonResponse({"error": "Méthode non autorisée."}, status=405)
    try:
        payload = json.loads(request.body)
        adresse = payload["address"].lower()
        signature = payload["signature"]
        chain_id = int(payload["chain_id"])
        challenge = request.session.get("wallet_challenge")
        if not re.fullmatch(r"0x[0-9a-f]{40}", adresse) or chain_id <= 0:
            raise ValueError("Adresse ou réseau invalide.")
        if not challenge or challenge["expire"] < time.time():
            raise ValueError("La demande a expiré. Recommencez.")
        expected_chain = getattr(settings, "BLOCKCHAIN_CHAIN_ID", None)
        if expected_chain and chain_id != int(expected_chain):
            raise ValueError("Le portefeuille est connecté au mauvais réseau.")
        recovered = recover_personal_signer(
            challenge["message"].encode("utf-8"), signature
        )
        if recovered.lower() != adresse:
            raise ValueError("La signature ne correspond pas à cette adresse.")
        if (
            request.user.adresse_blockchain
            and request.user.adresse_blockchain.lower() != adresse
            and request.user.role_blockchain_id in ROLES_EVM_PUBLIABLES
            and request.user.adresse_contrat_role.lower()
            == getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", "").lower()
            and request.user.deploiement_role.lower()
            == getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "").lower()
        ):
            raise ValueError("Révoquez d’abord le rôle de l’ancien portefeuille sur la blockchain.")
        if Utilisateur.objects.exclude(pk=request.user.pk).filter(
            adresse_blockchain__iexact=adresse, portefeuille_verifie=True
        ).exists():
            raise ValueError("Ce portefeuille est déjà lié à un autre compte.")
        if request.user.adresse_blockchain.lower() != adresse:
            request.user.transaction_role = ""
            # L'ancien rôle EVM 1 du propriétaire n'existe plus dans le flux actuel.
            if request.user.role == Utilisateur.Role.PROPRIETAIRE:
                request.user.role_blockchain_id = 0
            request.user.adresse_contrat_role = ""
            request.user.deploiement_role = ""
        request.user.adresse_blockchain = adresse
        request.user.portefeuille_verifie = True
        request.user.chain_id = chain_id
        request.user.save(update_fields=(
            "adresse_blockchain",
            "portefeuille_verifie",
            "chain_id",
            "transaction_role",
            "role_blockchain_id",
            "adresse_contrat_role",
            "deploiement_role",
        ))
        request.session.pop("wallet_challenge", None)
        return JsonResponse({"ok": True, "address": adresse, "chain_id": chain_id})
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        return JsonResponse({"error": str(error) or "Requête invalide."}, status=400)


def _contrat_et_portefeuille_admin(administrateur):
    """Vérifie que le compte connecté signe avec le portefeuille administrateur du contrat."""
    contrat = _contrat_configure()
    admin_address = getattr(settings, "BLOCKCHAIN_ADMIN_ADDRESS", "")
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", admin_address):
        raise ValueError("Configurez BLOCKCHAIN_ADMIN_ADDRESS avec le portefeuille de deploiement.")
    if not administrateur.portefeuille_verifie:
        raise ValueError("Liez dabord le portefeuille administrateur dans Mon profil.")
    if administrateur.adresse_blockchain.lower() != admin_address.lower():
        raise ValueError("Le portefeuille lie doit etre celui qui administre le contrat.")
    return contrat


@login_required
def synchroniser_role_blockchain(request, pk):
    if request.method != "POST" or not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    try:
        contrat = _contrat_et_portefeuille_admin(request.user)

        payload = json.loads(request.body)
        transaction_hash = payload["transaction_hash"]
        role_id = int(payload["role_id"])
        active = payload["active"]
        if not isinstance(active, bool):
            raise ValueError("Etat de role invalide.")
        if role_id not in ROLES_EVM_PUBLIABLES:
            raise ValueError(
                "Role non publiable : seuls les roles des organisations professionnelles "
                "sont inscrits sur le contrat (les proprietaires n'en ont pas besoin)."
            )
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", transaction_hash):
            raise ValueError("Hash de transaction invalide.")

        compte = get_object_or_404(Utilisateur, pk=pk)
        if not compte.role_valide:
            raise ValueError("L’administrateur doit d’abord valider le rôle de cet utilisateur.")
        if not compte.portefeuille_verifie:
            raise ValueError("L utilisateur doit dabord verifier son portefeuille.")
        if compte.chain_id != request.user.chain_id:
            raise ValueError("Les deux portefeuilles doivent utiliser le meme reseau EVM.")
        role_sur_contrat_courant = (
            compte.adresse_contrat_role.lower() == contrat.lower()
            and compte.deploiement_role.lower()
            == getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "").lower()
        )
        if active:
            if not compte.is_active or compte.is_superuser or compte.role_evm_id != role_id:
                raise ValueError("Le role demande ne correspond pas au compte actif dans AutoProof.")
            if not compte.organisation_conforme:
                raise ValueError("L organisation professionnelle doit etre validee par l administrateur.")
            if role_sur_contrat_courant and compte.role_blockchain_id not in {0, role_id}:
                raise ValueError("Revoquez dabord l ancien role sur la blockchain.")
        elif not role_sur_contrat_courant or compte.role_blockchain_id != role_id:
            raise ValueError("Ce role nest pas actuellement publie pour cet utilisateur.")

        address_topic = _address_topic(compte.adresse_blockchain)
        event_topic = keccak256(b"RoleModifie(address,uint8,bool)")
        data = "0x" + _mot_abi(role_id) + _mot_abi(active)
        receipt = verifier_recu_evenement(
            transaction_hash, event_topic, [address_topic], data, contrat
        )
        _valider_transaction(
            transaction_hash, request.user.adresse_blockchain, contrat,
            _calldata("decd17bc", compte.adresse_blockchain, role_id, active),
        )
        if receipt.get("from", "").lower() != request.user.adresse_blockchain.lower():
            raise ValueError("La transaction doit etre signee par le portefeuille administrateur.")

        compte.role_blockchain_id = role_id if active else 0
        compte.transaction_role = transaction_hash
        compte.adresse_contrat_role = contrat if active else ""
        compte.deploiement_role = (
            getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "") if active else ""
        )
        compte.save(update_fields=(
            "role_blockchain_id", "transaction_role", "adresse_contrat_role",
            "deploiement_role",
        ))
        return JsonResponse({"ok": True, "transaction_hash": transaction_hash})
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        return JsonResponse({"error": str(error) or "Requete invalide."}, status=400)
    except RuntimeError as error:
        return JsonResponse({"error": str(error)}, status=503)


def _lots_roles_en_attente(administrateur):
    comptes = [
        {"id": compte.pk, "address": compte.adresse_blockchain.lower(), "role": compte.role_evm_id}
        for compte in _organisations_en_attente_publication(administrateur)
    ]
    return [
        comptes[debut:debut + TAILLE_LOT_ROLES]
        for debut in range(0, len(comptes), TAILLE_LOT_ROLES)
    ]


@login_required
def publier_roles_en_lot(request):
    """Valide une transaction definirRolesEnLot signée par l'administrateur.

    Corps JSON : {"transaction_hash": "0x…", "utilisateurs": [pk, …]} dans l'ordre
    exact utilisé pour construire la transaction.
    """
    if request.method != "POST" or not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    try:
        contrat = _contrat_et_portefeuille_admin(request.user)
        payload = json.loads(request.body)
        transaction_hash = payload["transaction_hash"]
        identifiants = payload["utilisateurs"]
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", transaction_hash):
            raise ValueError("Hash de transaction invalide.")
        if (
            not isinstance(identifiants, list)
            or not identifiants
            or not all(type(pk) is int for pk in identifiants)
        ):
            raise ValueError("Liste d utilisateurs invalide.")
        if len(identifiants) > TAILLE_LOT_ROLES:
            raise ValueError(f"Un lot ne peut pas depasser {TAILLE_LOT_ROLES} comptes.")
        if len(set(identifiants)) != len(identifiants):
            raise ValueError("Un utilisateur apparait deux fois dans le lot.")

        with transaction.atomic():
            eligibles = {
                compte.pk: compte
                for compte in _organisations_en_attente_publication(request.user)
                .select_for_update()
                .filter(pk__in=identifiants)
            }
            if len(eligibles) != len(identifiants):
                raise ValueError(
                    "Certains comptes ne sont plus en attente de publication "
                    "(organisation non verifiee, portefeuille absent ou role deja publie)."
                )
            comptes = [eligibles[pk] for pk in identifiants]
            adresses = [compte.adresse_blockchain for compte in comptes]
            roles = [compte.role_evm_id for compte in comptes]

            _valider_transaction(
                transaction_hash, request.user.adresse_blockchain, contrat,
                _calldata_roles_en_lot(adresses, roles, [True] * len(comptes)),
            )
            event_topic = keccak256(b"RoleModifie(address,uint8,bool)")
            verifier_recu_evenements(
                transaction_hash,
                [
                    (event_topic, [_address_topic(adresse)], "0x" + _mot_abi(role) + _mot_abi(True))
                    for adresse, role in zip(adresses, roles)
                ],
                contrat,
            )
            for compte, role in zip(comptes, roles):
                compte.role_blockchain_id = role
                compte.transaction_role = transaction_hash
                compte.adresse_contrat_role = contrat
                compte.deploiement_role = getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "")
            Utilisateur.objects.bulk_update(
                comptes,
                (
                    "role_blockchain_id", "transaction_role", "adresse_contrat_role",
                    "deploiement_role",
                ),
            )
        return JsonResponse({
            "ok": True, "transaction_hash": transaction_hash, "publies": len(comptes),
        })
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        return JsonResponse({"error": str(error) or "Requete invalide."}, status=400)
    except RuntimeError as error:
        return JsonResponse({"error": str(error)}, status=503)


@login_required
def gestion_organisations(request):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    form = OrganisationCreationForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        justificatif = form.cleaned_data["justificatif"]
        if justificatif.size > 10 * 1024 * 1024:
            form.add_error("justificatif", "Le justificatif d\u00e9passe la limite de 10 Mo.")
        else:
            justificatif.seek(0)
            digest = hashlib.sha256(justificatif.read()).hexdigest()
            justificatif.seek(0)
            organisation = form.save(commit=False)
            organisation.empreinte_justificatif = digest
            organisation.justificatif_prive.save(
                justificatif.name, justificatif, save=False
            )
            organisation.save()
            messages.success(
                request,
                "Organisation ajout\u00e9e. Le justificatif reste priv\u00e9 jusqu\u2019\u00e0 sa v\u00e9rification.",
            )
            return redirect("gestionUtilisateur:organization_management")
    return render(request, "gestionUtilisateur/organization_management.html", {
        "form": form,
        "organisations": Organisation.objects.all().prefetch_related("membres"),
    })


@login_required
def verifier_organisation_blockchain(request, pk):
    if request.method != "POST" or not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    organisation = get_object_or_404(Organisation, pk=pk)
    organisation.statut = Organisation.Statut.VERIFIEE
    organisation.transaction_verification = ""
    organisation.save(update_fields=("statut", "transaction_verification"))
    if organisation.justificatif_prive:
        organisation.justificatif_prive.delete(save=True)
    messages.success(request, f"Organisation {organisation.nom} valid\u00e9e.")
    return redirect("gestionUtilisateur:organization_management")


@login_required
def gestion_utilisateurs(request):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied

    utilisateurs = Utilisateur.objects.all().order_by("-date_joined")
    recherche = request.GET.get("q", "").strip()
    role_filtre = request.GET.get("role", "")
    statut_filtre = request.GET.get("statut", "")

    if recherche:
        utilisateurs = utilisateurs.filter(
            Q(username__icontains=recherche)
            | Q(email__icontains=recherche)
            | Q(first_name__icontains=recherche)
            | Q(last_name__icontains=recherche)
        )
    if role_filtre:
        utilisateurs = utilisateurs.filter(role=role_filtre)
    if statut_filtre == "actif":
        utilisateurs = utilisateurs.filter(is_active=True)
    elif statut_filtre == "inactif":
        utilisateurs = utilisateurs.filter(is_active=False)

    page_obj = Paginator(utilisateurs, 10).get_page(request.GET.get("page"))
    adresse_contrat_courant = getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", "")
    deploiement_courant = getattr(settings, "BLOCKCHAIN_DEPLOYMENT_ID", "")
    for compte in page_obj.object_list:
        compte.role_publication_ancienne = bool(
            compte.role_blockchain_id
            and (
                not adresse_contrat_courant
                or compte.adresse_contrat_role.lower() != adresse_contrat_courant.lower()
                or compte.deploiement_role.lower() != deploiement_courant.lower()
            )
        )
        compte.role_publie_sur_contrat = bool(
            adresse_contrat_courant
            and compte.role_blockchain_id == compte.role_evm_id
            and compte.transaction_role
            and compte.adresse_contrat_role.lower() == adresse_contrat_courant.lower()
            and compte.deploiement_role.lower() == deploiement_courant.lower()
        )
    lots_roles = _lots_roles_en_attente(request.user) if request.user.chain_id else []
    return render(
        request,
        "gestionUtilisateur/user_management.html",
        {
            "page_obj": page_obj,
            "recherche": recherche,
            "role_filtre": role_filtre,
            "statut_filtre": statut_filtre,
            "roles": Utilisateur.Role.choices,
            "total_utilisateurs": Utilisateur.objects.count(),
            "utilisateurs_actifs": Utilisateur.objects.filter(is_active=True).count(),
            "comptes_a_valider": Utilisateur.objects.filter(role_valide=False).count(),
            "inscriptions_a_valider": Utilisateur.objects.filter(statut_inscription=Utilisateur.StatutInscription.EN_ATTENTE).count(),
            "roles_utilises": Utilisateur.objects.values("role").distinct().count(),
            "peut_editer_administrateurs": request.user.is_superuser,
            "contrat_blockchain": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
            "administrateur_contrat_configure": bool(
                re.fullmatch(
                    r"0x[0-9a-fA-F]{40}",
                    getattr(settings, "BLOCKCHAIN_ADMIN_ADDRESS", ""),
                )
            ),
            "portefeuille_admin_verifie": request.user.portefeuille_verifie,
            "portefeuille_admin": request.user.adresse_blockchain,
            "portefeuille_admin_autorise": (
                bool(getattr(settings, "BLOCKCHAIN_ADMIN_ADDRESS", ""))
                and request.user.adresse_blockchain.lower()
                == settings.BLOCKCHAIN_ADMIN_ADDRESS.lower()
            ),
            "blockchain_chain_id": getattr(settings, "BLOCKCHAIN_CHAIN_ID", "31337"),
            "lots_roles_en_attente": lots_roles,
            "nombre_roles_en_attente": sum(len(lot) for lot in lots_roles),
            "selector_roles_en_lot": _selector("definirRolesEnLot(address[],uint8[],bool[])"),
        },
    )


@login_required
def creer_utilisateur(request):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied

    form = UtilisateurCreationForm(request.POST or None)
    if not request.user.is_superuser:
        form.fields["role"].choices = tuple(
            choice for choice in form.fields["role"].choices
            if choice[0] != Utilisateur.Role.ADMINISTRATEUR
        )
    if request.method == "POST" and form.is_valid():
        utilisateur = form.save()
        messages.success(request, f"Le compte « {utilisateur.username} » a été créé.")
        return redirect("gestionUtilisateur:user_management")

    return render(
        request,
        "gestionUtilisateur/user_create.html",
        {"form": form},
    )


@login_required
def modifier_utilisateur(request, pk):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied

    utilisateur = get_object_or_404(Utilisateur, pk=pk)
    role_initial = utilisateur.role
    organisation_initiale_id = utilisateur.organisation_id
    actif_initial = utilisateur.is_active
    if (
        utilisateur.role == Utilisateur.Role.ADMINISTRATEUR
        and not request.user.is_superuser
    ):
        raise PermissionDenied

    form = UtilisateurModificationForm(
        request.POST or None,
        instance=utilisateur,
        autorise_admin=request.user.is_superuser,
    )
    if request.method == "POST" and form.is_valid():
        compte = form.save(commit=False)
        if (
            compte.role != role_initial
            or compte.organisation_id != organisation_initiale_id
            or compte.is_active != actif_initial
        ):
            compte.transaction_role = ""
        compte.is_staff = (
            compte.is_superuser
            or compte.role == Utilisateur.Role.ADMINISTRATEUR
        )
        compte.save()
        messages.success(request, f"Le compte « {compte.username} » a été mis à jour.")
        return redirect("gestionUtilisateur:user_management")

    return render(
        request,
        "gestionUtilisateur/user_edit.html",
        {"form": form, "compte": utilisateur},
    )


@login_required
def creer_voiture(request):
    if (
        request.user.is_superuser
        or request.user.role not in ROLES_ENREGISTREMENT_VEHICULE
    ):
        raise PermissionDenied
    if not _portefeuille_habilite(request.user):
        messages.error(request, "Vérifiez votre portefeuille et publiez d’abord votre rôle sur la blockchain.")
        return redirect("gestionUtilisateur:dashboard")
    est_garage = request.user.role == Utilisateur.Role.GARAGE_AGREE
    form = CreationVoitureForm(
        request.POST or None, chain_id=request.user.chain_id, est_garage=est_garage,
    )
    if request.method == "POST" and form.is_valid():
        voiture = form.save(commit=False)
        tx = form.cleaned_data["transaction_hash"]
        try:
            voiture.prix = 0
            if est_garage and not voiture.proprietaire_id:
                raise ValueError("Pour importer un vehicule en circulation, choisissez son proprietaire.")
            voiture.empreinte_identite = _valider_recu_creation(tx, voiture, request.user)
            voiture.transaction_creation = tx
            voiture.certifie_sur_chaine = True
            voiture.chain_id = request.user.chain_id
            voiture.enregistre_par = request.user
            voiture.save()
            _enregistrer_releve(voiture, request.user, voiture.kilometrage, tx)
            messages.success(request, "Le véhicule et son identité VIN sont confirmés par le contrat.")
            return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)
        except (ValueError, RuntimeError) as error:
            form.add_error(None, str(error))
    return render(request, "gestionUtilisateur/vehicle_create.html", {
        "form": form,
        "contrat_blockchain": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
        "wallet": request.user.adresse_blockchain,
        "blockchain_chain_id": request.user.chain_id,
        "est_garage": est_garage,
    })


def _enregistrer_releve(voiture, auteur, kilometrage, transaction_hash):
    """Ajoute le relevé affiché dans l'onglet Kilométrage du parc (si un kilométrage est déclaré)."""
    if kilometrage is None:
        return
    from voitures.services import releve
    releve(voiture, auteur, kilometrage, transaction_hash)


def _types_evenement_autorises(utilisateur, voiture=None):
    return {
        Utilisateur.Role.GARAGE_AGREE: (
            EvenementVehicule.Type.KILOMETRAGE,
            EvenementVehicule.Type.ENTRETIEN,
            EvenementVehicule.Type.REPARATION,
            EvenementVehicule.Type.REMPLACEMENT_PIECE,
        ),
        Utilisateur.Role.CENTRE_CONTROLE: (EvenementVehicule.Type.CONTROLE,),
        Utilisateur.Role.ASSUREUR: (EvenementVehicule.Type.SINISTRE,),
    }.get(utilisateur.role, ())

@login_required
def ajouter_evenement_vehicule(request, pk):
    if not _portefeuille_habilite(request.user):
        raise PermissionDenied
    voiture = get_object_or_404(Voiture, pk=pk, certifie_sur_chaine=True)
    if voiture.chain_id != request.user.chain_id:
        raise PermissionDenied
    types_autorises = _types_evenement_autorises(request.user, voiture)
    if not types_autorises or not _peut_intervenir(request.user, voiture):
        raise PermissionDenied

    form = EvenementVehiculeForm(request.POST or None, request.FILES or None)
    form.fields["type_evenement"].choices = tuple(
        choice for choice in EvenementVehicule.Type.choices if choice[0] in types_autorises
    )
    if request.method == "POST" and form.is_valid():
        valeurs = form.cleaned_data
        document = valeurs.get("document")
        if document and document.size > 10 * 1024 * 1024:
            form.add_error("document", "Le document depasse la limite de 10 Mo.")
        else:
            if document:
                digest = hashlib.sha256()
                for chunk in document.chunks():
                    digest.update(chunk)
                document_hash = digest.hexdigest()
                document.seek(0)
            else:
                document_hash = ""
            description = valeurs["description"].replace("\r\n", "\n").replace("\r", "\n").strip()
            kilometrage = valeurs.get("kilometrage")
            kilometrage_chaine = voiture.kilometrage if kilometrage is None else kilometrage
            payload = {
                "acteur": str(request.user.identifiant_pseudonyme),
                "description": description,
                "empreinte_document": document_hash,
                "kilometrage": kilometrage,
                "nonce": valeurs["nonce"],
                "type": valeurs["type_evenement"],
                "vin": voiture.vin,
            }
            empreinte = _empreinte(payload).hex()
            empreinte_globale = _empreinte_globale_apres(
                voiture, empreinte, kilometrage_chaine
            )
            try:
                if kilometrage_chaine < voiture.kilometrage:
                    raise ValueError("Le kilometrage ne peut pas diminuer.")
                type_id = _event_type_id(valeurs["type_evenement"])
                tx = valeurs["transaction_hash"]
                index_chaine = _valider_recu_evenement(
                    tx, voiture, request.user, type_id, empreinte,
                    document_hash, kilometrage_chaine, empreinte_globale,
                )
                with transaction.atomic():
                    evenement = form.save(commit=False)
                    evenement.voiture = voiture
                    evenement.auteur = request.user
                    evenement.description = description
                    evenement.kilometrage_chaine = kilometrage_chaine
                    evenement.empreinte_sha256 = empreinte
                    evenement.empreinte_document = document_hash
                    evenement.empreinte_globale_apres = empreinte_globale
                    evenement.index_chaine = index_chaine
                    evenement.transaction_hash = tx
                    evenement.confirme_sur_chaine = True
                    evenement.save()
                    if document:
                        suffix = "." + document.name.rsplit(".", 1)[-1].lower() if "." in document.name else ""
                        evenement.document_prive.save(
                            f"{uuid.uuid4().hex}{suffix}", document, save=True
                        )
                    voiture.kilometrage = kilometrage_chaine
                    voiture.empreinte_identite = empreinte_globale
                    voiture.save(update_fields=("kilometrage", "empreinte_identite", "date_modification"))
                    _enregistrer_releve(voiture, request.user, kilometrage, tx)
                messages.success(request, "Evenement et nouvelle empreinte du passeport confirmes sur la blockchain.")
                return redirect("gestionUtilisateur:vehicle_history", pk=voiture.pk)
            except (ValueError, RuntimeError) as error:
                form.add_error(None, str(error))
    return render(request, "gestionUtilisateur/event_create.html", {
        "form": form,
        "voiture": voiture,
        "contrat_blockchain": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
        "wallet": request.user.adresse_blockchain,
        "acteur": str(request.user.identifiant_pseudonyme),
        "empreinte_globale_actuelle": voiture.empreinte_identite,
        "kilometrage_actuel": voiture.kilometrage,
    })


@login_required
def partager_passeport(request, pk):
    voiture = get_object_or_404(Voiture, pk=pk, proprietaire=request.user, certifie_sur_chaine=True)
    if not request.user.portefeuille_verifie:
        raise PermissionDenied
    form = PartagePasseportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        acheteur = form.cleaned_data["acheteur"]
        autorise = form.cleaned_data["action"] == "grant"
        expiration = timezone.now() + timedelta(days=form.cleaned_data["duree"])
        with transaction.atomic():
            AutorisationPartage.objects.update_or_create(
                voiture=voiture,
                acheteur=acheteur,
                defaults={
                    "autorise_par": request.user,
                    "active": autorise,
                    "expire_le": expiration,
                    "transaction_hash": "",
                    "confirme_sur_chaine": False,
                },
            )
        messages.success(request, "Autorisation de consultation mise a jour dans AutoProof.")
        return redirect("gestionUtilisateur:vehicle_history", pk=voiture.pk)
    return render(request, "gestionUtilisateur/share_passport.html", {
        "form": form,
        "voiture": voiture,
        "partages": voiture.autorisations.select_related("acheteur"),
    })


@login_required
def historique_vehicule(request, pk):
    voiture = get_object_or_404(Voiture, pk=pk, certifie_sur_chaine=True)
    est_proprietaire = voiture.proprietaire_id == request.user.pk
    partage = _partage_valide(voiture, request.user)
    est_administrateur = est_administrateur_plateforme(request.user)
    evenements_personnels = voiture.evenements.filter(
        auteur=request.user, confirme_sur_chaine=True
    )
    vue_acteur = evenements_personnels.exists()
    if not (est_proprietaire or partage or est_administrateur or vue_acteur):
        raise PermissionDenied
    evenements = voiture.evenements.filter(confirme_sur_chaine=True).select_related("auteur")
    if not (est_proprietaire or partage or est_administrateur):
        evenements = evenements.filter(auteur=request.user)
    return render(request, "gestionUtilisateur/vehicle_history.html", {
        "voiture": voiture,
        "evenements": evenements,
        "est_proprietaire": est_proprietaire,
        "peut_afficher_qr": est_proprietaire or partage or est_administrateur,
        "vue_limitee": (partage and not est_proprietaire) or (
            vue_acteur and not est_proprietaire and not est_administrateur
        ),
        "vue_acteur": vue_acteur and not est_proprietaire and not est_administrateur,
    })


@login_required
def qr_passeport(request, pk):
    from voitures.roles import partages_valides

    voiture = get_object_or_404(Voiture, pk=pk, certifie_sur_chaine=True)
    autorise = (
        voiture.proprietaire_id == request.user.pk
        or est_administrateur_plateforme(request.user)
        or partages_valides().filter(voiture=voiture, acheteur=request.user).exists()
    )
    if not autorise:
        raise PermissionDenied

    url = reverse("voitures:qr_image", args=[voiture.pk])
    if request.GET.get("telecharger") == "1":
        url += "?telecharger=1"
    return redirect(url)



@login_required
def api_kilometrage(request, vin):
    if request.user.role != Utilisateur.Role.GARAGE_AGREE:
        raise PermissionDenied
    if not _portefeuille_habilite(request.user):
        raise PermissionDenied
    voiture = get_object_or_404(
        Voiture, vin__iexact=vin, certifie_sur_chaine=True
    )
    if voiture.chain_id != request.user.chain_id or not _peut_intervenir(request.user, voiture):
        raise PermissionDenied
    if request.method == "GET":
        return JsonResponse({
            "vin_hash": _vin_hash(voiture.vin).hex(),
            "empreinte_globale_actuelle": voiture.empreinte_identite,
            "kilometrage_actuel": voiture.kilometrage,
            "adresse_contrat": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
            "chain_id": voiture.chain_id,
        })
    if request.method != "POST":
        return JsonResponse({"error": "Utilisez GET ou POST."}, status=405)
    try:
        payload = json.loads(request.body)
        kilometrage = int(payload["kilometrage"])
        tx = payload["transaction_hash"]
        nonce = payload["nonce"]
        description = str(payload.get("description", "")).replace("\r\n", "\n").replace("\r", "\n").strip()
        document_hash = str(payload.get("empreinte_document", "")).lower()
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx):
            raise ValueError("Hash de transaction invalide.")
        if document_hash and not re.fullmatch(r"[0-9a-f]{64}", document_hash):
            raise ValueError("Empreinte de document invalide.")
        if not isinstance(nonce, str) or not 16 <= len(nonce) <= 64:
            raise ValueError("Nonce invalide.")
        if kilometrage < voiture.kilometrage:
            raise ValueError("Le kilometrage ne peut pas diminuer.")
        data = {
            "acteur": str(request.user.identifiant_pseudonyme),
            "description": description,
            "empreinte_document": document_hash,
            "kilometrage": kilometrage,
            "nonce": nonce,
            "type": EvenementVehicule.Type.KILOMETRAGE,
            "vin": voiture.vin,
        }
        proof_hash = _empreinte(data).hex()
        global_hash = _empreinte_globale_apres(voiture, proof_hash, kilometrage)
        index_chaine = _valider_recu_evenement(
            tx, voiture, request.user, _event_type_id(EvenementVehicule.Type.KILOMETRAGE),
            proof_hash, document_hash, kilometrage, global_hash,
        )
        with transaction.atomic():
            evenement = EvenementVehicule.objects.create(
                voiture=voiture,
                auteur=request.user,
                type_evenement=EvenementVehicule.Type.KILOMETRAGE,
                kilometrage=kilometrage,
                kilometrage_chaine=kilometrage,
                description=description,
                empreinte_document=document_hash,
                empreinte_sha256=proof_hash,
                empreinte_globale_apres=global_hash,
                index_chaine=index_chaine,
                transaction_hash=tx,
                confirme_sur_chaine=True,
            )
            voiture.kilometrage = kilometrage
            voiture.empreinte_identite = global_hash
            voiture.save(update_fields=("kilometrage", "empreinte_identite", "date_modification"))
            _enregistrer_releve(voiture, request.user, kilometrage, tx)
        return JsonResponse({
            "ok": True,
            "event_id": evenement.pk,
            "proof_hash": proof_hash,
            "transaction_hash": tx,
            "index_chaine": index_chaine,
        }, status=201)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        return JsonResponse({"error": str(error) or "Requete invalide."}, status=400)
    except RuntimeError as error:
        return JsonResponse({"error": str(error)}, status=503)


@login_required
def api_preuve_blockchain(request):
    if request.method != "POST":
        return JsonResponse({"error": "Utilisez POST."}, status=405)
    try:
        from voitures.roles import a_acces

        payload = json.loads(request.body)
        event = EvenementVehicule.objects.select_related("voiture", "auteur").filter(
            empreinte_sha256=payload["proof_hash"],
            transaction_hash=payload["transaction_hash"],
            confirme_sur_chaine=True,
        ).first()
        if event is None:
            return JsonResponse({"valid": False, "error": "Preuve introuvable."}, status=404)
        # Propriétaire, créateur du passeport, partage valide, administrateur,
        # ou professionnel ayant lui-même déclaré un événement sur ce véhicule.
        if not (
            a_acces(request.user, event.voiture)
            or event.voiture.evenements.filter(auteur=request.user, confirme_sur_chaine=True).exists()
        ):
            return JsonResponse(
                {"valid": False, "error": "Vous n'avez pas accès aux preuves de ce véhicule."},
                status=403,
            )
        if event.type_evenement == EvenementVehicule.Type.CESSION:
            transfert = get_object_or_404(
                TransfertVehicule,
                voiture=event.voiture,
                transaction_finalisation=event.transaction_hash,
                statut=TransfertVehicule.Statut.EFFECTUE,
            )
            index, empreinte_cession = _valider_acceptation_transfert(
                event.transaction_hash, transfert
            )
            if (
                empreinte_cession != event.empreinte_sha256
                or transfert.empreinte_acte_cession != event.empreinte_document
                or transfert.empreinte_globale_apres != event.empreinte_globale_apres
            ):
                raise ValueError("Les empreintes de la cession ne correspondent pas aux données vérifiées.")
        else:
            index = _valider_recu_evenement(
                event.transaction_hash,
                event.voiture,
                event.auteur,
                _event_type_id(event.type_evenement),
                event.empreinte_sha256,
                event.empreinte_document,
                event.kilometrage_chaine,
                event.empreinte_globale_apres,
            )
        if event.index_chaine is not None and index != event.index_chaine:
            raise ValueError("Index de l evenement different de la preuve stockee.")
        # À ce stade, event.empreinte_document est prouvée identique à celle gravée dans la transaction.
        # On recalcule l'empreinte du fichier réellement conservé : s'il a été remplacé ou retouché,
        # elle ne correspond plus à l'empreinte protégée par la blockchain.
        document_verifie = False
        if event.empreinte_document and event.document_prive:
            digest = hashlib.sha256()
            try:
                with event.document_prive.open("rb") as fichier:
                    for bloc in iter(lambda: fichier.read(64 * 1024), b""):
                        digest.update(bloc)
            except OSError:
                return JsonResponse({
                    "valid": False,
                    "error": "Le justificatif certifié a disparu du stockage privé.",
                })
            if digest.hexdigest() != event.empreinte_document.lower():
                return JsonResponse({
                    "valid": False,
                    "error": "Fraude détectée : le fichier justificatif a été modifié ou remplacé "
                             "depuis sa certification (son empreinte ne correspond plus à la blockchain).",
                })
            document_verifie = True
        return JsonResponse({
            "valid": True,
            "document_verifie": document_verifie,
            "vin_hash": _vin_hash(event.voiture.vin).hex(),
            "proof_hash": event.empreinte_sha256,
            "document_hash": event.empreinte_document,
            "transaction_hash": event.transaction_hash,
            "index_chaine": index,
        })
    except Http404:
        return JsonResponse({"valid": False, "error": "Preuve de cession introuvable."}, status=404)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        return JsonResponse({"valid": False, "error": str(error) or "Preuve invalide."}, status=400)
    except RuntimeError as error:
        return JsonResponse({"valid": False, "error": str(error)}, status=503)


def inscription_utilisateur(request):
    if request.user.is_authenticated:
        return redirect("gestionUtilisateur:dashboard")
    form = InscriptionUtilisateurForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            utilisateur = form.save(commit=False)
            role = utilisateur.role
            if role in ROLES_ORGANISATION:
                if form.cleaned_data.get("nouvelle_organisation"):
                    document = form.cleaned_data["justificatif_organisation"]
                    digest = hashlib.sha256()
                    for chunk in document.chunks():
                        digest.update(chunk)
                    document.seek(0)
                    organisation = Organisation(
                        nom=form.cleaned_data["nom_organisation"].strip(),
                        type=ROLES_ORGANISATION[role],
                        numero_enregistrement=form.cleaned_data[
                            "numero_enregistrement_organisation"
                        ].strip(),
                        empreinte_justificatif=digest.hexdigest(),
                        statut=Organisation.Statut.EN_ATTENTE,
                    )
                    organisation.justificatif_prive.save(
                        document.name, document, save=False
                    )
                    organisation.save()
                    utilisateur.organisation = organisation
                else:
                    utilisateur.organisation = form.cleaned_data["organisation"]
                    document = form.cleaned_data["justificatif_rattachement"]
                    digest = hashlib.sha256()
                    for chunk in document.chunks():
                        digest.update(chunk)
                    document.seek(0)
                    utilisateur.empreinte_rattachement = digest.hexdigest()
                    utilisateur.justificatif_rattachement.save(
                        document.name, document, save=False
                    )
                utilisateur.is_active = False
                utilisateur.role_valide = False
                utilisateur.statut_inscription = Utilisateur.StatutInscription.EN_ATTENTE
            utilisateur.save()
        if role in ROLES_ORGANISATION:
            messages.success(
                request,
                "Votre demande professionnelle a \u00e9t\u00e9 envoy\u00e9e. Un administrateur v\u00e9rifiera l\u2019organisation et votre justificatif avant d\u2019activer le compte.",
            )
        else:
            messages.success(
                request,
                "Votre compte est cr\u00e9\u00e9. Liez votre portefeuille pour recevoir ou g\u00e9rer un v\u00e9hicule.",
            )
        return redirect("gestionUtilisateur:login")
    return render(request, "gestionUtilisateur/register.html", {"form": form})



@login_required
def demandes_inscription(request):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    allowed = {"en_attente", "approuvee", "refusee", "toutes"}
    statut = request.GET.get("statut", "en_attente")
    if statut not in allowed:
        statut = "en_attente"
    demandes = Utilisateur.objects.filter(is_superuser=False).select_related(
        "organisation", "decide_par"
    )
    if statut != "toutes":
        demandes = demandes.filter(statut_inscription=statut)
    demandes = demandes.order_by("-date_joined")
    return render(request, "gestionUtilisateur/registration_requests.html", {
        "demandes": demandes,
        "filtre": statut,
        "comptages": {
            code: Utilisateur.objects.filter(
                statut_inscription=code, is_superuser=False
            ).count()
            for code in ("en_attente", "approuvee", "refusee")
        },
    })


@login_required
def decider_inscription(request, pk):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    decision = request.POST.get("decision")
    if decision not in ("approuver", "refuser"):
        return HttpResponseBadRequest("D\u00e9cision invalide")

    with transaction.atomic():
        demande = get_object_or_404(
            Utilisateur.objects.select_for_update().select_related("organisation"),
            pk=pk,
            statut_inscription=Utilisateur.StatutInscription.EN_ATTENTE,
            is_superuser=False,
        )
        organisation = demande.organisation
        type_attendu = ROLES_ORGANISATION.get(demande.role)
        if decision == "approuver" and type_attendu:
            if not organisation or organisation.type != type_attendu:
                messages.error(request, "Le r\u00f4le professionnel ne correspond pas \u00e0 l\u2019organisation.")
                return redirect("gestionUtilisateur:registration_requests")
            if organisation.statut != Organisation.Statut.VERIFIEE:
                messages.error(request, "V\u00e9rifiez d\u2019abord l\u2019organisation avant d\u2019approuver ce compte.")
                return redirect("gestionUtilisateur:registration_requests")

        if decision == "refuser" and organisation and organisation.statut == Organisation.Statut.EN_ATTENTE:
            if not organisation.membres.exclude(pk=demande.pk).exists():
                if organisation.justificatif_prive:
                    organisation.justificatif_prive.delete(save=True)

        demande.statut_inscription = (
            Utilisateur.StatutInscription.APPROUVEE
            if decision == "approuver"
            else Utilisateur.StatutInscription.REFUSEE
        )
        demande.is_active = decision == "approuver"
        demande.role_valide = decision == "approuver"
        demande.is_staff = False
        demande.date_decision_inscription = timezone.now()
        demande.decide_par = request.user
        demande.save(update_fields=(
            "statut_inscription", "is_active", "role_valide", "is_staff",
            "date_decision_inscription", "decide_par",
        ))
        if demande.justificatif_rattachement:
            demande.justificatif_rattachement.delete(save=True)

    if decision == "approuver":
        try:
            send_mail(
                "AutoProof : votre compte a \u00e9t\u00e9 approuv\u00e9",
                f"Bonjour {demande.first_name or demande.username},\n\n"
                "Votre compte AutoProof est activ\u00e9. Vous pouvez maintenant vous connecter.",
                settings.DEFAULT_FROM_EMAIL,
                [demande.email],
                fail_silently=False,
            )
            messages.success(request, f"Compte {demande.username} activ\u00e9; e-mail envoy\u00e9.")
        except Exception:
            logger.exception("\u00c9chec de l\u2019e-mail d\u2019approbation pour le compte %s", demande.pk)
            messages.warning(request, f"Compte activ\u00e9, mais e-mail non envoy\u00e9 \u00e0 {demande.email}.")
    else:
        messages.info(request, f"Demande de {demande.username} refus\u00e9e.")
    return redirect("gestionUtilisateur:registration_requests")


@login_required
def document_evenement_prive(request, pk):
    evenement = get_object_or_404(
        EvenementVehicule.objects.select_related("voiture", "auteur"),
        pk=pk, confirme_sur_chaine=True,
    )
    utilisateur = request.user
    autorise = (
        est_administrateur_plateforme(utilisateur)
        or evenement.auteur_id == utilisateur.pk
        or evenement.voiture.proprietaire_id == utilisateur.pk
        or evenement.voiture.enregistre_par_id == utilisateur.pk
    )
    if not autorise:
        raise PermissionDenied
    if not evenement.document_prive:
        raise Http404("Document justificatif non disponible")
    ext = evenement.document_prive.name.rsplit(".", 1)[-1].lower()
    response = FileResponse(
        evenement.document_prive.open("rb"),
        as_attachment=True,
        filename=f"justificatif_evenement_{evenement.pk}.{ext}",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def justificatif_organisation_prive(request, pk):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    organisation = get_object_or_404(Organisation, pk=pk)
    if not organisation.justificatif_prive:
        raise Http404("Justificatif non disponible")
    ext = organisation.justificatif_prive.name.rsplit(".", 1)[-1]
    return FileResponse(
        organisation.justificatif_prive.open("rb"),
        as_attachment=True,
        filename=f"justificatif_organisation_{pk}.{ext}",
    )


@login_required
def justificatif_rattachement_prive(request, pk):
    if not est_administrateur_plateforme(request.user):
        raise PermissionDenied
    compte = get_object_or_404(Utilisateur, pk=pk)
    if not compte.justificatif_rattachement:
        raise Http404("Justificatif de rattachement non disponible")
    ext = compte.justificatif_rattachement.name.rsplit(".", 1)[-1]
    return FileResponse(
        compte.justificatif_rattachement.open("rb"),
        as_attachment=True,
        filename=f"rattachement_{pk}.{ext}",
    )


def inscription_acheteur(request):
    """Conserve l’ancienne URL, désormais ouverte à tous les rôles métier."""
    return inscription_utilisateur(request)


@login_required
def catalogue_voitures(request):
    voitures = Voiture.objects.filter(statut=Voiture.Statut.DISPONIBLE, certifie_sur_chaine=True)
    return render(request, "gestionUtilisateur/car_list.html", {
        "voitures": voitures,
        "administrateur": est_administrateur_plateforme(request.user),
        "peut_ajouter_voiture": (
            request.user.role in ROLES_ENREGISTREMENT_VEHICULE
            and not request.user.is_superuser
        ),
    })


@login_required
def detail_voiture(request, pk):
    voiture = get_object_or_404(Voiture, pk=pk, certifie_sur_chaine=True)
    est_proprietaire = voiture.proprietaire_id == request.user.pk
    est_enregistre_par = voiture.enregistre_par_id == request.user.pk
    a_evenement_personnel = voiture.evenements.filter(
        auteur=request.user, confirme_sur_chaine=True
    ).exists()
    transfert = voiture.transferts.filter(
        statut=TransfertVehicule.Statut.EN_ATTENTE
    ).select_related("ancien_proprietaire", "nouveau_proprietaire").first()
    est_destinataire_transfert = bool(
        transfert and transfert.nouveau_proprietaire_id == request.user.pk
    )
    if (
        voiture.statut != Voiture.Statut.DISPONIBLE
        and not est_proprietaire
        and not est_enregistre_par
        and not a_evenement_personnel
        and not est_destinataire_transfert
        and not est_administrateur_plateforme(request.user)
    ):
        raise PermissionDenied
    partage = _partage_valide(voiture, request.user)
    est_administrateur = est_administrateur_plateforme(request.user)
    types_evenement = _types_evenement_autorises(request.user, voiture)
    peut_declarer_evenement = (
        bool(types_evenement)
        and _portefeuille_habilite(request.user)
        and _peut_intervenir(request.user, voiture)
    )
    if request.user.role in {
        Utilisateur.Role.PROPRIETAIRE,
        Utilisateur.Role.ACHETEUR_POTENTIEL,
    } and est_proprietaire:
        action_evenement_label = "Ajouter un relevé kilométrique"
    elif request.user.role == Utilisateur.Role.GARAGE_AGREE:
        action_evenement_label = "Enregistrer un entretien ou une réparation"
    elif request.user.role == Utilisateur.Role.CENTRE_CONTROLE:
        action_evenement_label = "Enregistrer un contrôle technique"
    elif request.user.role == Utilisateur.Role.ASSUREUR:
        action_evenement_label = "Déclarer un sinistre"
    else:
        action_evenement_label = "Déclarer un événement"
    if types_evenement and not peut_declarer_evenement:
        if not _portefeuille_verifie_sur_reseau(request.user):
            message_evenement_bloque = "Liez et vérifiez votre portefeuille sur le même réseau que le véhicule."
        elif not _peut_intervenir(request.user, voiture):
            message_evenement_bloque = "Le propriétaire doit d'abord vous accorder un partage temporaire de ce passeport."
        else:
            message_evenement_bloque = "Le rôle de votre organisation doit être validé et publié par l'administrateur."
    else:
        message_evenement_bloque = ""
    peut_demander_transfert = (
        est_proprietaire
        and _portefeuille_verifie_sur_reseau(request.user)
        and not transfert
    )
    return render(request, "gestionUtilisateur/car_detail.html", {
        "voiture": voiture,
        "est_proprietaire": est_proprietaire,
        "est_enregistre_par": est_enregistre_par,
        "est_administrateur": est_administrateur,
        "est_acheteur_partage": partage,
        "a_evenement_personnel": a_evenement_personnel,
        "transfert": transfert,
        "est_destinataire_transfert": est_destinataire_transfert,
        "transfert_expire": bool(transfert and timezone.now() > transfert.expiration),
        "peut_demander_transfert": peut_demander_transfert,
        "peut_associer_proprietaire": bool(est_enregistre_par and request.user.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR and voiture.proprietaire_id is None),
        "doit_lier_portefeuille_transfert": est_proprietaire and not peut_demander_transfert and not transfert,
        "peut_gerer_transfert": bool(
            transfert
            and request.user.pk in {
                transfert.ancien_proprietaire_id,
                transfert.nouveau_proprietaire_id,
            }
            and _portefeuille_verifie_sur_reseau(request.user)
            and request.user.chain_id == voiture.chain_id
        ),
        "transfert_accept_url": reverse(
            "gestionUtilisateur:transfer_action", args=[voiture.pk, "accepter"]
        ),
        "transfert_cancel_url": reverse(
            "gestionUtilisateur:transfer_action", args=[voiture.pk, "annuler"]
        ),
        "transfert_expire_url": reverse(
            "gestionUtilisateur:transfer_action", args=[voiture.pk, "nettoyer"]
        ),
        "selector_accept": _selector("accepterTransfert(bytes32)"),
        "selector_cancel": _selector("annulerTransfert(bytes32)"),
        "selector_cleanup": _selector("nettoyerTransfertExpire(bytes32)"),
        "vin_hash": _vin_hash(voiture.vin).hex(),
        "wallet": request.user.adresse_blockchain,
        "chain_id": voiture.chain_id,
        "contract": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
        "peut_voir_historique": est_proprietaire or partage or est_administrateur or a_evenement_personnel,
        "peut_declarer_evenement": peut_declarer_evenement,
        "action_evenement_label": action_evenement_label,
        "message_evenement_bloque": message_evenement_bloque,
    })


@login_required
def demander_transfert_vehicule(request, pk):
    voiture = get_object_or_404(
        Voiture, pk=pk, proprietaire=request.user,
        certifie_sur_chaine=True,
    )
    if (
        not _portefeuille_verifie_sur_reseau(request.user)
        or voiture.chain_id != request.user.chain_id
    ):
        raise PermissionDenied
    if voiture.transferts.filter(statut=TransfertVehicule.Statut.EN_ATTENTE).exists():
        messages.info(request, "Une demande de transfert est déjà en attente pour ce véhicule.")
        return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)

    form = DemandeTransfertVehiculeForm(
        request.POST or None,
        request.FILES or None,
        proprietaire=request.user,
    )
    if request.method == "POST" and form.is_valid():
        valeurs = form.cleaned_data
        nouveau = valeurs["nouveau_proprietaire"]
        document_hash = hashlib.sha256(valeurs["acte_cession"].read()).hexdigest()
        empreinte_globale = _empreinte({
            "ancien_proprietaire": str(request.user.identifiant_pseudonyme),
            "empreinte_acte_cession": document_hash,
            "empreinte_precedente": voiture.empreinte_identite,
            "nouveau_proprietaire": str(nouveau.identifiant_pseudonyme),
            "type": "cession",
            "vin": voiture.vin.strip().upper(),
        }).hex()
        try:
            if nouveau.chain_id != voiture.chain_id or not _portefeuille_verifie_sur_reseau(nouveau):
                raise ValueError("Le nouveau propriétaire doit avoir un portefeuille actif sur le même réseau.")
            expiration = _valider_demande_transfert(
                valeurs["transaction_hash"], voiture, request.user, nouveau,
                document_hash, empreinte_globale,
            )
            with transaction.atomic():
                TransfertVehicule.objects.create(
                    voiture=voiture,
                    ancien_proprietaire=request.user,
                    nouveau_proprietaire=nouveau,
                    empreinte_acte_cession=document_hash,
                    empreinte_globale_apres=empreinte_globale,
                    transaction_demande=valeurs["transaction_hash"],
                    expiration=datetime.fromtimestamp(expiration, tz=datetime_timezone.utc),
                )
            messages.success(
                request,
                "Demande inscrite sur la blockchain. Le nouveau propriétaire doit l'accepter avant l'expiration.",
            )
            return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)
        except (IntegrityError, RuntimeError, ValueError) as error:
            form.add_error(None, str(error) or "Une demande de transfert est déjà en attente.")

    return render(request, "gestionUtilisateur/transfer_request.html", {
        "form": form,
        "voiture": voiture,
        "wallet": request.user.adresse_blockchain,
        "chain_id": voiture.chain_id,
        "contract": getattr(settings, "BLOCKCHAIN_CONTRACT_ADDRESS", ""),
        "selector": _selector("demanderTransfert(bytes32,address,bytes32,bytes32)"),
        "ancien_pseudo": str(request.user.identifiant_pseudonyme),
        "empreinte_precedente": voiture.empreinte_identite,
    })


@login_required
def action_transfert_vehicule(request, pk, action):
    if request.method != "POST":
        return HttpResponse("Méthode non autorisée.", status=405)
    if action not in {"accepter", "annuler", "nettoyer"}:
        return HttpResponse("Action inconnue.", status=404)
    transfert = get_object_or_404(
        TransfertVehicule.objects.select_related(
            "voiture", "ancien_proprietaire", "nouveau_proprietaire"
        ),
        voiture_id=pk,
        statut=TransfertVehicule.Statut.EN_ATTENTE,
    )
    voiture = transfert.voiture
    if not _portefeuille_verifie_sur_reseau(request.user) or request.user.chain_id != voiture.chain_id:
        raise PermissionDenied
    if action == "accepter" and request.user.pk != transfert.nouveau_proprietaire_id:
        raise PermissionDenied
    if action == "annuler" and request.user.pk != transfert.ancien_proprietaire_id:
        raise PermissionDenied
    if action == "nettoyer":
        if request.user.pk not in {
            transfert.ancien_proprietaire_id, transfert.nouveau_proprietaire_id,
        } and not est_administrateur_plateforme(request.user):
            raise PermissionDenied
        if timezone.now() <= transfert.expiration:
            messages.error(request, "Cette demande n'a pas encore expiré.")
            return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)

    tx = request.POST.get("transaction_hash", "").lower()
    if not re.fullmatch(r"0x[0-9a-f]{64}", tx):
        messages.error(request, "Hash de transaction invalide. Recommencez la signature dans MetaMask.")
        return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)

    contract = _contrat_configure()
    vin_hash = _vin_hash(voiture.vin)
    signer = request.user.adresse_blockchain
    signatures = {
        "accepter": "accepterTransfert(bytes32)",
        "annuler": "annulerTransfert(bytes32)",
        "nettoyer": "nettoyerTransfertExpire(bytes32)",
    }
    try:
        _valider_transaction(
            tx, signer, contract,
            _calldata(_selector(signatures[action]), vin_hash.hex()),
        )
        if action == "accepter":
            receipt = verifier_recu_evenement(
                tx,
                keccak256(b"TransfertEffectue(bytes32,address,address)"),
                [
                    vin_hash,
                    _address_topic(transfert.ancien_proprietaire.adresse_blockchain),
                    _address_topic(transfert.nouveau_proprietaire.adresse_blockchain),
                ],
                "0x",
                contract,
            )
            verifier_recu_evenement(
                tx,
                keccak256(b"DonneesVehiculeModifiees(bytes32,bytes32)"),
                [vin_hash],
                "0x" + transfert.empreinte_globale_apres,
                contract,
            )
            auteur_topic = "0x" + _address_topic(
                transfert.nouveau_proprietaire.adresse_blockchain
            ).hex()
            type_topic = "0x" + _mot_abi(6)
            evenement_topic = "0x" + keccak256(
                b"EvenementAjoute(bytes32,uint256,uint8,address)"
            ).hex()
            event_index = None
            for log in receipt.get("logs", []):
                topics = [item.lower() for item in log.get("topics", [])]
                if (
                    log.get("address", "").lower() == contract.lower()
                    and len(topics) == 4
                    and topics[0] == evenement_topic.lower()
                    and topics[1] == ("0x" + vin_hash.hex()).lower()
                    and topics[3] == auteur_topic.lower()
                    and log.get("data", "0x").lower() == type_topic.lower()
                ):
                    event_index = int(topics[2], 16)
                    break
            if event_index is None:
                raise ValueError("L'événement Cession attendu est absent du reçu blockchain.")
            empreinte_cession = keccak256(
                vin_hash
                + _address_topic(transfert.ancien_proprietaire.adresse_blockchain)
                + _address_topic(transfert.nouveau_proprietaire.adresse_blockchain)
                + bytes.fromhex(transfert.empreinte_acte_cession)
            ).hex()
            with transaction.atomic():
                EvenementVehicule.objects.create(
                    voiture=voiture,
                    type_evenement=EvenementVehicule.Type.CESSION,
                    kilometrage=voiture.kilometrage,
                    kilometrage_chaine=voiture.kilometrage,
                    description="Cession acceptée par le nouveau propriétaire.",
                    empreinte_document=transfert.empreinte_acte_cession,
                    empreinte_sha256=empreinte_cession,
                    empreinte_globale_apres=transfert.empreinte_globale_apres,
                    index_chaine=event_index,
                    auteur=transfert.nouveau_proprietaire,
                    transaction_hash=tx,
                    confirme_sur_chaine=True,
                )
                voiture.proprietaire = transfert.nouveau_proprietaire
                voiture.empreinte_identite = transfert.empreinte_globale_apres
                voiture.statut = Voiture.Statut.VENDUE
                voiture.save(update_fields=("proprietaire", "empreinte_identite", "statut"))
                voiture.autorisations.filter(active=True).update(active=False)
                transfert.statut = TransfertVehicule.Statut.EFFECTUE
                transfert.transaction_finalisation = tx
                transfert.date_finalisation = timezone.now()
                transfert.save(update_fields=(
                    "statut", "transaction_finalisation", "date_finalisation",
                ))
            messages.success(request, "Transfert confirmé sur la blockchain. Le passeport est maintenant au nouveau propriétaire.")
        else:
            verifier_recu_evenement(
                tx,
                keccak256(b"TransfertAnnule(bytes32)"),
                [vin_hash],
                "0x",
                contract,
            )
            transfert.statut = (
                TransfertVehicule.Statut.EXPIRE
                if action == "nettoyer"
                else TransfertVehicule.Statut.ANNULE
            )
            transfert.transaction_finalisation = tx
            transfert.date_finalisation = timezone.now()
            transfert.save(update_fields=(
                "statut", "transaction_finalisation", "date_finalisation",
            ))
            messages.success(request, "La demande de transfert a été annulée sur la blockchain.")
    except (RuntimeError, ValueError) as error:
        messages.error(request, str(error))
    return redirect("gestionUtilisateur:car_detail", pk=voiture.pk)


@login_required
def mes_vehicules(request):
    voitures = Voiture.objects.filter(certifie_sur_chaine=True).filter(
        Q(proprietaire=request.user)
        | _q_partage_valide(request.user)
        | Q(enregistre_par=request.user)
        | Q(evenements__auteur=request.user, evenements__confirme_sur_chaine=True)
    ).annotate(
        evenement_personnel=Exists(EvenementVehicule.objects.filter(
            voiture_id=OuterRef("pk"), auteur=request.user, confirme_sur_chaine=True
        ))
    ).distinct().select_related("proprietaire", "enregistre_par")
    transferts_recus = TransfertVehicule.objects.filter(
        nouveau_proprietaire=request.user,
        statut=TransfertVehicule.Statut.EN_ATTENTE,
    ).select_related("voiture", "ancien_proprietaire")
    return render(request, "gestionUtilisateur/my_vehicles.html", {
        "voitures": voitures,
        "transferts_recus": transferts_recus,
    })
