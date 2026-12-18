"""Autorisations sur une fiche, indépendantes de la simple connexion Django."""
from django.db.models import Q
from django.utils import timezone
from gestionUtilisateur.models import AutorisationPartage, Utilisateur, Voiture


def est_admin(user):
    return user.is_authenticated and (user.is_superuser or (
        user.is_active and user.role == Utilisateur.Role.ADMINISTRATEUR
    ))


ROLES_PROFESSIONNELS = {
    Utilisateur.Role.GARAGE_AGREE,
    Utilisateur.Role.ASSUREUR,
    Utilisateur.Role.CENTRE_CONTROLE,
    Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR,
}


def partages_valides():
    return AutorisationPartage.objects.filter(active=True).filter(
        Q(expire_le__isnull=True) | Q(expire_le__gt=timezone.now())
    )


def accessibles(user):
    """Passeports certifies visibles par tout compte actif; brouillons prives."""
    qs = Voiture.objects.select_related('proprietaire', 'enregistre_par')
    if not user.is_authenticated or not user.is_active:
        return qs.none()
    if est_admin(user):
        return qs

    # Une voiture certifiee est consultable dans le parc par les professionnels (garages,
    # assureurs, centres de controle, constructeurs), qui doivent pouvoir intervenir dessus.
    # Les particuliers (proprietaires, acheteurs) ne voient que leurs vehicules ou ceux
    # pour lesquels le proprietaire leur a accorde un partage encore valide.
    # Les brouillons restent limites a leur proprietaire, createur ou beneficiaire.
    partage = Q(autorisations__acheteur=user, autorisations__active=True) & (
        Q(autorisations__expire_le__isnull=True) |
        Q(autorisations__expire_le__gt=timezone.now())
    )
    visible = Q(proprietaire=user) | Q(enregistre_par=user) | partage
    if user.role in ROLES_PROFESSIONNELS:
        visible |= Q(certifie_sur_chaine=True)
    return qs.filter(visible).distinct()


def a_acces(user, voiture):
    if not user.is_authenticated or not user.is_active:
        return False
    if est_admin(user) or voiture.proprietaire_id == user.pk or voiture.enregistre_par_id == user.pk:
        return True
    return partages_valides().filter(voiture=voiture, acheteur=user).exists()


def droits(user, voiture):
    from gestionUtilisateur.views import _peut_intervenir, _portefeuille_habilite, _types_evenement_autorises
    r = user.role if user.is_authenticated else None
    admin = est_admin(user)
    owner = bool(user.is_authenticated and voiture.proprietaire_id == user.pk)
    creator = bool(user.is_authenticated and voiture.enregistre_par_id == user.pk)
    active = voiture.dossier_statut != 'archive'
    accessible = a_acces(user, voiture)
    professionnel = r in {
        Utilisateur.Role.GARAGE_AGREE,
        Utilisateur.Role.ASSUREUR,
        Utilisateur.Role.CENTRE_CONTROLE,
    } and voiture.certifie_sur_chaine
    meme_reseau = bool(user.is_authenticated and user.chain_id == voiture.chain_id)
    intervenant = bool(user.is_authenticated and _peut_intervenir(user, voiture))
    # Tout garage agréé (organisation validée) peut compléter la fiche de n'importe quel véhicule certifié.
    garage_agree = bool(
        r == Utilisateur.Role.GARAGE_AGREE and user.is_active and user.role_valide
        and voiture.certifie_sur_chaine
    )
    return {
        'private': admin or owner or creator,
        'buyer': r == Utilisateur.Role.ACHETEUR_POTENTIEL,
        # Assureurs et centres de contrôle déclarent leurs événements mais ne modifient
        # la fiche que s'ils l'ont enregistrée ou ont reçu un partage du propriétaire.
        'can_edit': active and (owner or creator or garage_agree or (professionnel and accessible)),
        'can_validate': active and (admin or creator),
        'can_archive': admin,
        'can_share': active and (admin or owner or creator),
        'can_declare': active and professionnel and meme_reseau and intervenant
                       and bool(_types_evenement_autorises(user)) and _portefeuille_habilite(user),
        'can_transfer': active and owner and _portefeuille_habilite(user) and voiture.certifie_sur_chaine,
        # Le relevé kilométrique est un événement « Autre » que le contrat réserve aux garages.
        'can_km': active and professionnel and meme_reseau and intervenant
                  and r == Utilisateur.Role.GARAGE_AGREE
                  and _portefeuille_habilite(user),
    }


def interface_role(request):
    user = request.user
    noms = dict(Utilisateur.Role.choices)
    r = 'Administrateur' if est_admin(user) else noms.get(getattr(user, 'role', ''), 'Visiteur')
    return {'role_label': r}
