"""Menu latéral commun à toutes les pages, adapté au rôle du compte connecté."""
from django import template
from django.urls import NoReverseMatch, reverse

from gestionUtilisateur.models import Utilisateur

register = template.Library()

# Icônes au trait (24×24), dessinées avec currentColor.
ICONES = {
    "accueil": "M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
    "valider": "M9 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21v-1a6 6 0 0 1 6-6h2M15 18l2 2 4-4",
    "comptes": "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21v-1a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v1"
               "M16 3.5a4 4 0 0 1 0 7.5M22 21v-1a6 6 0 0 0-4-5.6",
    "organisation": "M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M2 21h20M8 7h4M8 11h4M8 15h4",
    "voiture": "M3 13l2.2-5.6A2 2 0 0 1 7.1 6h9.8a2 2 0 0 1 1.9 1.4L21 13v5H3zM3 13h18M6 18v2M18 18v2"
               "M7 15.5h.01M17 15.5h.01",
    "ajouter": "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 8v8M8 12h8",
    "partage": "M18 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 22a3 3 0 1 0 0-6 "
               "3 3 0 0 0 0 6zM8.6 13.5l6.8 4M15.4 6.5l-6.8 4",
    "catalogue": "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
    "chaine": "M3 9h6v6H3zM15 9h6v6h-6zM9 12h6",
    "portefeuille": "M3 7a2 2 0 0 1 2-2h13v4M3 7v11a2 2 0 0 0 2 2h15v-5M3 7h16a1 1 0 0 1 1 1v3"
                    "M16 13h5v4h-5a2 2 0 0 1 0-4z",
    "profil": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21v-1a7 7 0 0 1 7-7h2a7 7 0 0 1 7 7v1",
    "reglages": "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4"
                "M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4",
    "garage": "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z",
    "controle": "M9 4h6v3H9zM9 5H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3M9 14l2 2 4-4",
    "bouclier": "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
}

# Pages qui allument le lien « Parc » (fiche, historique, formulaires d'un véhicule…).
PAGES_VEHICULE = ("voitures:", "gestionUtilisateur:car_detail", "gestionUtilisateur:vehicle_history",
                  "gestionUtilisateur:event_create", "gestionUtilisateur:transfer_request",
                  "gestionUtilisateur:passport_share", "gestionUtilisateur:vehicle_qr")


def _lien(libelle, url, icone, actif_sur=()):
    try:
        adresse = reverse(url)
    except NoReverseMatch:
        return None
    return {"libelle": libelle, "url": adresse, "icone": ICONES[icone], "actif_sur": (url, *actif_sur)}


def _sections(user):
    from gestionUtilisateur.views import ROLES_ENREGISTREMENT_VEHICULE, _portefeuille_habilite

    role = user.role
    admin = user.is_superuser or (user.is_active and role == Utilisateur.Role.ADMINISTRATEUR)
    peut_certifier = (not user.is_superuser and role in ROLES_ENREGISTREMENT_VEHICULE
                      and _portefeuille_habilite(user))
    parc = lambda libelle, icone="voiture": _lien(  # noqa: E731
        libelle, "voitures:liste", icone, PAGES_VEHICULE)
    certifier = lambda libelle: _lien(libelle, "gestionUtilisateur:vehicle_create", "ajouter") \
        if peut_certifier else None  # noqa: E731

    sections = [("", [_lien("Tableau de bord", "gestionUtilisateur:dashboard", "accueil")])]
    if admin:
        sections += [
            ("Administration", [
                _lien("Demandes d'inscription", "gestionUtilisateur:registration_requests", "valider",
                      ("gestionUtilisateur:registration_decision",)),
                _lien("Comptes utilisateurs", "gestionUtilisateur:user_management", "comptes",
                      ("gestionUtilisateur:user_create", "gestionUtilisateur:user_edit")),
                _lien("Organisations", "gestionUtilisateur:organization_management", "organisation"),
            ]),
            ("Véhicules", [parc("Parc automobile")]),
            ("Blockchain", [_lien("Explorateur blockchain", "voitures:explorateur", "chaine")]),
        ]
        if user.is_superuser:
            sections[-1][1].append(_lien("Administration Django", "admin:index", "reglages"))
    elif role == Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR:
        sections.append(("Véhicules", [parc("Parc automobile"), certifier("Certifier un véhicule")]))
    elif role == Utilisateur.Role.GARAGE_AGREE:
        sections.append(("Atelier", [parc("Véhicules", "garage"), certifier("Importer un véhicule")]))
    elif role == Utilisateur.Role.CENTRE_CONTROLE:
        sections.append(("Contrôles", [parc("Véhicules à contrôler", "controle"),
                                       certifier("Importer un véhicule")]))
    elif role == Utilisateur.Role.ASSUREUR:
        sections.append(("Assurance", [parc("Dossiers véhicules", "bouclier")]))
    elif role == Utilisateur.Role.PROPRIETAIRE:
        sections.append(("Mes véhicules", [
            parc("Mes passeports"),
            _lien("Partages et cessions", "gestionUtilisateur:my_vehicles", "partage"),
        ]))
    elif role == Utilisateur.Role.ACHETEUR_POTENTIEL:
        sections.append(("Achat", [
            _lien("Catalogue", "gestionUtilisateur:car_list", "catalogue"),
            parc("Passeports partagés", "partage"),
        ]))
    compte = "Mon profil" if admin or role == Utilisateur.Role.ACHETEUR_POTENTIEL else "Profil et portefeuille"
    icone = "profil" if compte == "Mon profil" else "portefeuille"
    sections.append(("Mon compte", [_lien(compte, "gestionUtilisateur:profile", icone,
                                          ("gestionUtilisateur:password_change",))]))
    return [(titre, [lien for lien in liens if lien]) for titre, liens in sections]


@register.inclusion_tag("navigation/menu.html", takes_context=True)
def menu_principal(context):
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"sections": [], "role": ""}
    vue = getattr(getattr(request, "resolver_match", None), "view_name", "") or ""
    sections = _sections(user)
    # Un seul lien actif : la correspondance exacte d'abord, puis le préfixe (ex. « voitures: »).
    exact = next((l for _, liens in sections for l in liens if vue in l["actif_sur"]), None)
    prefixe = None if exact else next(
        (l for _, liens in sections for l in liens
         if any(m.endswith(":") and vue.startswith(m) for m in l["actif_sur"])
         and vue not in ("voitures:explorateur", "voitures:diagnostic")), None)
    actif = exact or prefixe
    for _, liens in sections:
        for lien in liens:
            lien["actif"] = lien is actif
    role = "Administrateur" if (user.is_superuser or user.role == Utilisateur.Role.ADMINISTRATEUR) \
        else user.get_role_display()
    return {"sections": sections, "role": role}
