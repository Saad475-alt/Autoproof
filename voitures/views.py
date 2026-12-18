"""Gestion unifiée du parc: les preuves de transaction restent dans gestionUtilisateur."""
import json
import re
from datetime import timedelta
from io import BytesIO
from urllib.request import Request, urlopen
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from gestionUtilisateur.models import AutorisationPartage, Utilisateur, Voiture
from gestionUtilisateur.views import (
    _address_topic, _calldata, _contrat_configure, _portefeuille_habilite,
    _selector, _valider_recu_creation, _valider_transaction, _vin_hash,
)
from gestionUtilisateur.blockchain import keccak256, verifier_recu_evenement
from .forms import AssocierProprietaireInitialForm, FicheForm, PartageTemporaireForm
from .qr import lien_passeport
from .roles import a_acces, accessibles, droits, est_admin
from .services import journaliser


def _voiture_accessible(request, pk):
    return get_object_or_404(accessibles(request.user), pk=pk)


def _retour_detail(pk, tab=None):
    url = reverse('voitures:detail', args=[pk])
    return url + ('?onglet=' + tab if tab else '')


@login_required
@require_GET
def liste(request):
    qs = accessibles(request.user)
    q = request.GET.get('q', '').strip()[:100]
    if q:
        qs = qs.filter(Q(vin__icontains=q) | Q(marque__icontains=q) |
                       Q(modele__icontains=q) | Q(immatriculation__icontains=q))
    statut = request.GET.get('statut', '')
    if statut in ('brouillon', 'valide', 'archive'):
        qs = qs.filter(dossier_statut=statut)
    page = Paginator(qs.order_by('-date_ajout', '-pk'), 12).get_page(request.GET.get('page'))
    return render(request, 'voitures/liste.html', {
        'voitures': page.object_list, 'page_obj': page, 'recherche': q,
        'statut_filtre': statut,
        'peut_creer': request.user.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR
                      and _portefeuille_habilite(request.user) and not request.user.is_superuser,
        'total': accessibles(request.user).count(),
    })


def _passeport_present_sur_chaine(voiture):
    """True si la transaction de création existe et a réussi sur le nœud actuel.

    False si elle est absente (réseau local réinitialisé), None si le nœud ne répond pas.
    """
    from gestionUtilisateur.blockchain import get_transaction_receipt

    if not voiture.transaction_creation:
        return False
    try:
        recu = get_transaction_receipt(voiture.transaction_creation)
    except RuntimeError:
        return None
    return bool(recu and int(recu.get('status', '0x0'), 16) == 1)


@login_required
@require_GET
def detail(request, pk):
    voiture = _voiture_accessible(request, pk)
    cap = droits(request.user, voiture)
    tab = request.GET.get('onglet', 'identite')
    sections = ['identite', 'interventions', 'kilometrage', 'preuves', 'documents']
    if cap['private']:
        sections.append('historique')
    if cap['can_share']:
        sections.extend(['partages', 'transferts'])
    if tab not in sections:
        raise PermissionDenied
    return render(request, 'voitures/detail.html', {
        'voiture': voiture, 'caps': cap, 'onglet': tab,
        'can_report': True,  # la page n'est servie qu'à qui peut voir le passeport
        'can_restore_chain': bool(
            request.user.role in {Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR, Utilisateur.Role.GARAGE_AGREE}
            and voiture.certifie_sur_chaine and voiture.chain_id == request.user.chain_id
            and _portefeuille_habilite(request.user) and not request.user.is_superuser
            # Le contrat exige un propriétaire quand c'est un garage qui inscrit le passeport.
            and (request.user.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR or voiture.proprietaire_id)
            and _passeport_present_sur_chaine(voiture) is False
        ),
        'can_assign_owner': bool(request.user.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR
                                 and voiture.enregistre_par_id == request.user.pk
                                 and voiture.proprietaire_id is None and voiture.certifie_sur_chaine
                                 and _portefeuille_habilite(request.user)
                                 and voiture.chain_id == request.user.chain_id),
        'journal': voiture.journal.select_related('auteur') if cap['private'] else [],
        'releves': voiture.releves.select_related('auteur'),
        'evenements': voiture.evenements.filter(confirme_sur_chaine=True).select_related('auteur'),
        'partages': voiture.autorisations.select_related('acheteur') if cap['can_share'] else [],
        'transferts': voiture.transferts.select_related('ancien_proprietaire', 'nouveau_proprietaire')
                     if cap['can_share'] else [],
        'qr_url': lien_passeport(request, voiture),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def restaurer_passeport_blockchain(request, pk):
    voiture = _voiture_accessible(request, pk)
    if (
        request.user.is_superuser
        or request.user.role not in {
            Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR,
            Utilisateur.Role.GARAGE_AGREE,
        }
        or not voiture.certifie_sur_chaine
        or not _portefeuille_habilite(request.user)
        or voiture.chain_id != request.user.chain_id
    ):
        raise PermissionDenied
    if request.user.role == Utilisateur.Role.GARAGE_AGREE and not voiture.proprietaire_id:
        raise PermissionDenied
    if request.method == 'GET' and _passeport_present_sur_chaine(voiture):
        messages.info(request, 'Ce passeport est déjà inscrit sur le contrat actuel : aucune restauration nécessaire.')
        return redirect(_retour_detail(pk))

    erreur = ''
    if request.method == 'POST':
        tx = request.POST.get('transaction_hash', '').strip().lower()
        if not re.fullmatch(r'0x[0-9a-f]{64}', tx):
            erreur = 'Hash de transaction invalide.'
        else:
            try:
                empreinte = _valider_recu_creation(tx, voiture, request.user)
                voiture.transaction_creation = tx
                voiture.empreinte_identite = empreinte
                voiture.save(update_fields=('transaction_creation', 'empreinte_identite', 'date_modification'))
                messages.success(request, 'Passeport re-inscrit sur le contrat actuel. Vous pouvez maintenant ajouter l’intervention.')
                return redirect(_retour_detail(pk, 'interventions'))
            except (ValueError, RuntimeError) as exc:
                erreur = str(exc)

    owner = (
        voiture.proprietaire.adresse_blockchain
        if voiture.proprietaire_id and voiture.proprietaire.adresse_blockchain
        else '0x' + '0' * 40
    )
    return render(request, 'voitures/restaurer_blockchain.html', {
        'voiture': voiture,
        'contrat': _contrat_configure(),
        'wallet': request.user.adresse_blockchain,
        'chain_id': voiture.chain_id,
        'vin_hash': _vin_hash(voiture.vin).hex(),
        'owner': owner,
        'marque': voiture.marque,
        'modele': voiture.modele,
        'annee': voiture.annee,
        'kilometrage': voiture.kilometrage,
        'erreur': erreur,
        'selector': _selector('enregistrerVehicule(bytes32,address,bytes32,uint256)'),
        'role_id': request.user.role_evm_id,
        'role_check_selector': _selector('verifierRole(address,uint8)'),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def associer_proprietaire_initial(request, pk):
    voiture = _voiture_accessible(request, pk)
    if not (request.user.role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR
            and voiture.enregistre_par_id == request.user.pk
            and voiture.proprietaire_id is None and voiture.certifie_sur_chaine
            and _portefeuille_habilite(request.user)
            and voiture.chain_id == request.user.chain_id):
        raise PermissionDenied
    form = AssocierProprietaireInitialForm(request.POST or None, chain_id=voiture.chain_id)
    if request.method == 'POST' and form.is_valid():
        owner = form.cleaned_data['proprietaire']
        tx = form.cleaned_data['transaction_hash']
        contract = _contrat_configure()
        vin_hash = _vin_hash(voiture.vin)
        selector = _selector('associerProprietaireInitial(bytes32,address)')
        try:
            _valider_transaction(
                tx, request.user.adresse_blockchain, contract,
                _calldata(selector, vin_hash.hex(), owner.adresse_blockchain),
            )
            verifier_recu_evenement(
                tx, keccak256(b'ProprietaireInitialAssocie(bytes32,address)'),
                [vin_hash, _address_topic(owner.adresse_blockchain)], None, contract,
            )
            voiture.proprietaire = owner
            voiture.save(update_fields=['proprietaire', 'date_modification'])
            journaliser(voiture, request.user, 'vente', {
                'Proprietaire': {'avant': '', 'apres': owner.username},
            })
            messages.success(request, 'Acheteur associe au passeport et confirme sur la blockchain.')
            return redirect(_retour_detail(pk))
        except (ValueError, RuntimeError) as exc:
            form.add_error(None, str(exc))
    return render(request, 'voitures/associer_proprietaire.html', {
        'form': form, 'voiture': voiture, 'wallet': request.user.adresse_blockchain,
        'chain_id': voiture.chain_id, 'contract': _contrat_configure(),
        'selector': _selector('associerProprietaireInitial(bytes32,address)'),
        'vin_hash': _vin_hash(voiture.vin).hex(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def modifier(request, pk):
    voiture = _voiture_accessible(request, pk)
    if not droits(request.user, voiture)['can_edit']:
        raise PermissionDenied
    form = FicheForm(request.POST or None, instance=voiture)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            courant = Voiture.objects.select_for_update().get(pk=pk)
            if not droits(request.user, courant)['can_edit']:
                raise PermissionDenied
            champs = list(form.Meta.fields)
            changements = {
                field: {'avant': str(getattr(courant, field) or ''),
                        'apres': str(form.cleaned_data.get(field) or '')}
                for field in champs if getattr(courant, field) != form.cleaned_data.get(field)
            }
            for field in champs:
                setattr(courant, field, form.cleaned_data.get(field))
            if changements:
                courant.save(update_fields=champs + ['date_modification'])
                journaliser(courant, request.user, 'fiche', changements)
        messages.success(request, 'Informations complémentaires enregistrées et journalisées (hors chaîne).')
        return redirect(_retour_detail(pk, 'historique'))
    return render(request, 'voitures/formulaire.html', {
        'form': form, 'voiture': voiture,
        'titre': 'Compléter la fiche du véhicule',
        'description': 'Ces métadonnées sont conservées dans Django et ne remplacent pas une certification blockchain.',
    })


@login_required
@require_POST
def statut(request, pk):
    with transaction.atomic():
        voiture = get_object_or_404(Voiture.objects.select_for_update(), pk=pk)
        if not a_acces(request.user, voiture):
            raise PermissionDenied
        cap = droits(request.user, voiture)
        action = request.POST.get('action')
        avant = voiture.dossier_statut
        if action == 'valider' and cap['can_validate'] and voiture.dossier_statut == 'brouillon':
            if voiture.champs_manquants or not voiture.certifie_sur_chaine:
                messages.error(request, 'Dossier incomplet ou véhicule non certifié sur la blockchain.')
                return redirect(_retour_detail(pk))
            voiture.dossier_statut = 'valide'
        elif action == 'archiver' and cap['can_archive'] and voiture.dossier_statut != 'archive':
            voiture.dossier_statut_avant_archive = voiture.dossier_statut
            voiture.dossier_statut = 'archive'
        elif action == 'restaurer' and cap['can_archive'] and voiture.dossier_statut == 'archive':
            voiture.dossier_statut = voiture.dossier_statut_avant_archive
        else:
            raise PermissionDenied
        voiture.save(update_fields=['dossier_statut', 'dossier_statut_avant_archive', 'date_modification'])
        journaliser(voiture, request.user, 'statut', {'Statut': {'avant': avant, 'apres': voiture.dossier_statut}})
    messages.success(request, 'Statut administratif du dossier mis à jour.')
    return redirect(_retour_detail(pk))


@login_required
@require_http_methods(['GET', 'POST'])
def partager(request, pk):
    voiture = _voiture_accessible(request, pk)
    if not droits(request.user, voiture)['can_share']:
        raise PermissionDenied
    form = PartageTemporaireForm(request.POST or None, acteur=request.user)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            voiture = Voiture.objects.select_for_update().get(pk=pk)
            if not droits(request.user, voiture)['can_share']:
                raise PermissionDenied
            cible = form.cleaned_data['beneficiaire']
            expire = timezone.now() + timedelta(days=form.cleaned_data['duree'])
            AutorisationPartage.objects.update_or_create(
                voiture=voiture, acheteur=cible,
                defaults={'autorise_par': request.user, 'active': True, 'expire_le': expire,
                          'transaction_hash': '', 'confirme_sur_chaine': False},
            )
            journaliser(voiture, request.user, 'partage', {
                'Accès accordé': {'avant': '', 'apres': f'{cible.username} jusqu’au {expire:%d/%m/%Y %H:%M}'},
            })
        messages.success(request, 'Accès temporaire accordé. Aucune transaction blockchain n’est nécessaire.')
        return redirect(_retour_detail(pk, 'partages'))
    return render(request, 'voitures/formulaire.html', {
        'form': form, 'voiture': voiture, 'titre': 'Partager le passeport',
        'description': 'Autorisation de consultation limitée de 1 à 90 jours. Révocable à tout moment.',
    })


@login_required
@require_POST
def revoquer(request, pk, partage_pk):
    with transaction.atomic():
        voiture = _voiture_accessible(request, pk)
        if not droits(request.user, voiture)['can_share']:
            raise PermissionDenied
        partage = get_object_or_404(AutorisationPartage.objects.select_for_update(), voiture=voiture, pk=partage_pk)
        if partage.active:
            partage.active = False
            partage.save(update_fields=['active'])
            journaliser(voiture, request.user, 'partage', {
                'Accès révoqué': {'avant': partage.acheteur.username, 'apres': 'Révoqué'}
            })
    messages.success(request, 'Autorisation révoquée.')
    return redirect(_retour_detail(pk, 'partages'))


@login_required
@require_GET
def ouvrir_qr(request, identifiant):
    voiture = get_object_or_404(accessibles(request.user), identifiant_qr=identifiant)
    return redirect('voitures:detail', pk=voiture.pk)


@login_required
@require_GET
def image_qr(request, pk):
    import qrcode
    voiture = _voiture_accessible(request, pk)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=8, border=4)
    qr.add_data(lien_passeport(request, voiture))
    qr.make(fit=True)
    flux = BytesIO()
    qr.make_image(fill_color='black', back_color='white').save(flux, format='PNG')
    response = HttpResponse(flux.getvalue(), content_type='image/png')
    response['Cache-Control'] = 'private, no-store'
    response['Content-Disposition'] = ('attachment' if request.GET.get('telecharger') == '1' else 'inline') + f'; filename="passeport-{voiture.identifiant_qr}.png"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@require_GET
def preparer_transfert(request, pk):
    """Ancienne URL du parc : la cession passe par le parcours unique de gestionUtilisateur."""
    voiture = _voiture_accessible(request, pk)
    if not droits(request.user, voiture)['can_transfer']:
        raise PermissionDenied
    return redirect('gestionUtilisateur:transfer_request', pk=voiture.pk)


def _rpc(method, params):
    payload = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
    req = Request(settings.BLOCKCHAIN_RPC_URL, payload, {'Content-Type': 'application/json'})
    with urlopen(req, timeout=5) as answer:
        result = json.loads(answer.read())
    if result.get('error'):
        raise ValueError('Le nœud RPC signale une erreur.')
    return result.get('result')


@login_required
@require_GET
def explorateur(request):
    """Explorateur pédagogique : blocs, transactions, passeports et adresses du nœud local."""
    from . import explorateur as exp

    if not est_admin(request.user):
        raise PermissionDenied
    onglet = request.GET.get('onglet', 'transactions')
    if onglet not in {'transactions', 'passeports', 'acteurs'}:
        onglet = 'transactions'
    contexte = {'onglet': onglet}
    try:
        contexte['reseau'] = exp.reseau()
        annuaire = exp.Annuaire()
        if onglet == 'transactions':
            contexte['dernier_bloc'], contexte['blocs'] = exp.blocs(annuaire)
            contexte['max_blocs'] = exp.MAX_BLOCS
        elif onglet == 'passeports':
            recherche = re.sub(r'\s+', '', request.GET.get('vin', '')).upper()[:17]
            passeports = exp.passeports(annuaire)
            if recherche:
                passeports = [p for p in passeports if recherche in (p['voiture'].vin or '').upper()]
            contexte['passeports'] = passeports
            contexte['recherche_vin'] = recherche
        else:
            contexte['acteurs'] = exp.acteurs(annuaire)
    except exp.NoeudIndisponible as exc:
        contexte['erreur'] = str(exc)
    return render(request, 'voitures/explorateur.html', contexte)


@login_required
@require_GET
def diagnostic(request):
    if not est_admin(request.user):
        raise PermissionDenied
    checks = {}
    try:
        rpc_chain = int(_rpc('eth_chainId', []), 16)
        checks['chain_id'] = rpc_chain
        checks['reseau_correct'] = rpc_chain == int(settings.BLOCKCHAIN_CHAIN_ID)
        contrat = settings.BLOCKCHAIN_CONTRACT_ADDRESS
        checks['code_contrat_present'] = bool(re.fullmatch(r'0x[0-9a-fA-F]{40}', contrat)
            and _rpc('eth_getCode', [contrat, 'latest']) not in (None, '0x', '0x0'))
    except (OSError, ValueError, TypeError) as exc:
        checks['erreur'] = 'RPC inaccessible ou réponse invalide'
        checks['reseau_correct'] = False
        checks['code_contrat_present'] = False
    checks['ok'] = bool(checks['reseau_correct'] and checks['code_contrat_present'])
    return render(request, 'voitures/diagnostic.html', {'checks': checks,
        'contrat': settings.BLOCKCHAIN_CONTRACT_ADDRESS, 'chain_id_attendu': settings.BLOCKCHAIN_CHAIN_ID})

