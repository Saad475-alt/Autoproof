"""Explorateur pédagogique du nœud Ethereum local.

Lit directement le nœud (blocs, transactions, reçus, état du contrat), décode les
appels et les événements du contrat PasseportVehicule, et relie chaque valeur
brute (adresse, identifiant, empreinte) à sa signification dans AutoProof.
Lecture seule : aucune transaction n'est envoyée.
"""
import hashlib
import json
from datetime import datetime, timezone as dt_timezone
from urllib.request import Request, urlopen

from django.conf import settings

from gestionUtilisateur.blockchain import keccak256
from gestionUtilisateur.models import EvenementVehicule, Utilisateur, Voiture

MAX_BLOCS = 300

ROLES = {0: "Aucun", 1: "Propriétaire", 2: "Garage", 3: "Assureur",
         4: "Centre de contrôle", 5: "Constructeur / importateur"}
TYPES_EVENEMENT = {0: "Création", 1: "Entretien", 2: "Réparation", 3: "Contrôle technique",
                   4: "Accident / sinistre", 5: "Remplacement de pièce", 6: "Cession",
                   7: "Exportation", 8: "Mise à jour des données", 9: "Autre / relevé km"}

# Fonctions du contrat : signature -> (libellé, noms des paramètres)
FONCTIONS = {
    "definirRole(address,uint8,bool)": ("Publier / retirer un rôle", ["compte", "role", "actif"]),
    "definirRolesEnLot(address[],uint8[],bool[])": ("Publier des rôles en lot", ["comptes", "roles", "actifs"]),
    "transfererAdministration(address)": ("Transférer l'administration", ["nouvelAdministrateur"]),
    "enregistrerVehicule(bytes32,address,bytes32,uint256)": (
        "Créer un passeport", ["idVehicule", "proprietaire", "empreinteDonnees", "kilometrageInitial"]),
    "associerProprietaireInitial(bytes32,address)": ("Associer le premier propriétaire", ["idVehicule", "proprietaire"]),
    "modifierEmpreinteDonnees(bytes32,bytes32)": ("Corriger l'empreinte", ["idVehicule", "nouvelleEmpreinte"]),
    "ajouterEvenement(bytes32,uint8,bytes32,bytes32,uint256,bytes32)": (
        "Déclarer un événement", ["idVehicule", "typeEvenement", "empreinteEvenement",
                                  "empreinteDocument", "nouveauKilometrage", "nouvelleEmpreinteGlobale"]),
    "demanderTransfert(bytes32,address,bytes32,bytes32)": (
        "Demander une cession", ["idVehicule", "nouveauProprietaire", "empreinteActeCession", "nouvelleEmpreinteGlobale"]),
    "accepterTransfert(bytes32)": ("Accepter une cession", ["idVehicule"]),
    "annulerTransfert(bytes32)": ("Annuler une cession", ["idVehicule"]),
    "nettoyerTransfertExpire(bytes32)": ("Clore une cession expirée", ["idVehicule"]),
}

# Événements : signature -> (libellé, [(nom, type, indexé)])
EVENEMENTS = {
    "RoleModifie(address,uint8,bool)": ("RoleModifie", [("compte", "address", True), ("role", "uint8", False), ("actif", "bool", False)]),
    "AdministrationTransferee(address,address)": ("AdministrationTransferee", [("ancien", "address", True), ("nouveau", "address", True)]),
    "PasseportEnregistre(bytes32,address,bytes32)": ("PasseportEnregistre", [("idVehicule", "bytes32", True), ("proprietaire", "address", True), ("empreinteDonnees", "bytes32", False)]),
    "ProprietaireInitialAssocie(bytes32,address)": ("ProprietaireInitialAssocie", [("idVehicule", "bytes32", True), ("proprietaire", "address", True)]),
    "DonneesVehiculeModifiees(bytes32,bytes32)": ("DonneesVehiculeModifiees", [("idVehicule", "bytes32", True), ("nouvelleEmpreinte", "bytes32", False)]),
    "EvenementAjoute(bytes32,uint256,uint8,address)": ("EvenementAjoute", [("idVehicule", "bytes32", True), ("indexEvenement", "uint256", True), ("typeEvenement", "uint8", False), ("auteur", "address", True)]),
    "TransfertDemande(bytes32,address,address,uint256)": ("TransfertDemande", [("idVehicule", "bytes32", True), ("ancienProprietaire", "address", True), ("nouveauProprietaire", "address", True), ("expiration", "uint256", False)]),
    "TransfertEffectue(bytes32,address,address)": ("TransfertEffectue", [("idVehicule", "bytes32", True), ("ancienProprietaire", "address", True), ("nouveauProprietaire", "address", True)]),
    "TransfertAnnule(bytes32)": ("TransfertAnnule", [("idVehicule", "bytes32", True)]),
}

SELECTEURS = {"0x" + keccak256(sig.encode()).hex()[:8]: sig for sig in FONCTIONS}
TOPICS = {"0x" + keccak256(sig.encode()).hex(): sig for sig in EVENEMENTS}


class NoeudIndisponible(Exception):
    pass


def rpc(method, params):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = Request(settings.BLOCKCHAIN_RPC_URL, payload, {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=8) as reponse:
            resultat = json.loads(reponse.read())
    except OSError as exc:
        raise NoeudIndisponible("Le nœud blockchain ne répond pas.") from exc
    if resultat.get("error"):
        return None
    return resultat.get("result")


def selecteur(signature):
    return keccak256(signature.encode()).hex()[:8]


def mot(valeur):
    """Encode une valeur statique sur 32 octets (hex sans 0x)."""
    if isinstance(valeur, bool):
        valeur = int(valeur)
    if isinstance(valeur, int):
        return format(valeur, "064x")
    texte = valeur.lower().removeprefix("0x")
    return texte.rjust(64, "0")


def appel(signature, *args):
    """eth_call en lecture sur le contrat ; None si la fonction échoue (revert)."""
    data = "0x" + selecteur(signature) + "".join(mot(a) for a in args)
    resultat = rpc("eth_call", [{"to": settings.BLOCKCHAIN_CONTRACT_ADDRESS, "data": data}, "latest"])
    if resultat in (None, "0x"):
        return None
    brut = resultat.removeprefix("0x")
    return [brut[i:i + 64] for i in range(0, len(brut), 64)]


def _adresse(mot_hex):
    return "0x" + mot_hex[-40:]


def _decoder_statique(type_, mot_hex):
    if type_ == "address":
        return _adresse(mot_hex)
    if type_ == "bool":
        return int(mot_hex, 16) != 0
    if type_.startswith("uint"):
        return int(mot_hex, 16)
    return "0x" + mot_hex


def _decoder_parametres(types, brut):
    mots = [brut[i:i + 64] for i in range(0, len(brut), 64)]
    valeurs = []
    for position, type_ in enumerate(types):
        if type_.endswith("[]"):
            debut = int(mots[position], 16) // 32
            longueur = int(mots[debut], 16)
            valeurs.append([_decoder_statique(type_[:-2], mots[debut + 1 + i]) for i in range(longueur)])
        else:
            valeurs.append(_decoder_statique(type_, mots[position]))
    return valeurs


def _types(signature):
    interieur = signature[signature.index("(") + 1:-1]
    return [t for t in interieur.split(",") if t]


class Annuaire:
    """Traduit adresses et identifiants bruts en noms compréhensibles."""

    def __init__(self):
        self.contrat = settings.BLOCKCHAIN_CONTRACT_ADDRESS.lower()
        self.admin = getattr(settings, "BLOCKCHAIN_ADMIN_ADDRESS", "").lower()
        self.comptes = {}
        for u in Utilisateur.objects.exclude(adresse_blockchain=""):
            self.comptes[u.adresse_blockchain.lower()] = u
        self.vehicules = {}
        for v in Voiture.objects.all():
            self.vehicules["0x" + hashlib.sha256(v.vin.strip().upper().encode("ascii")).hexdigest()] = v
        self.evenements = {e.empreinte_sha256.lower(): e for e in EvenementVehicule.objects.all()}

    def adresse(self, adresse):
        a = (adresse or "").lower()
        if a == "0x" + "0" * 40:
            return {"adresse": a, "nom": "Aucune (adresse nulle)", "role": ""}
        if a == self.contrat:
            return {"adresse": a, "nom": "Contrat PasseportVehicule", "role": "contrat"}
        u = self.comptes.get(a)
        if u:
            return {"adresse": a, "nom": u.username, "role": u.get_role_display()}
        if a == self.admin:
            return {"adresse": a, "nom": "Administrateur du contrat", "role": ""}
        return {"adresse": a, "nom": "Compte inconnu d'AutoProof", "role": ""}

    def vehicule(self, id_hex):
        v = self.vehicules.get(id_hex.lower())
        return f"{v.marque} {v.modele} · VIN {v.vin}" if v else "Véhicule inconnu d'AutoProof"

    def interpreter(self, nom, type_, valeur):
        """Renvoie (valeur affichée, explication)."""
        if type_ == "address":
            info = self.adresse(valeur)
            return valeur, f"{info['nom']}" + (f" ({info['role']})" if info["role"] else "")
        if nom == "idVehicule":
            return valeur, "SHA-256 du VIN → " + self.vehicule(valeur)
        if nom == "role":
            return valeur, ROLES.get(valeur, "?")
        if nom == "typeEvenement":
            return valeur, TYPES_EVENEMENT.get(valeur, "?")
        if nom == "actif":
            return valeur, "rôle accordé" if valeur else "rôle retiré"
        if nom in ("empreinteEvenement",):
            e = self.evenements.get(str(valeur).removeprefix("0x"))
            return valeur, (f"SHA-256 de « {e.get_type_evenement_display()} » du {e.date_creation:%d/%m/%Y} "
                            f"(description privée restée dans Django)"
                            if e else "empreinte SHA-256 de l'événement (données hors chaîne)")
        if nom == "empreinteDocument":
            return valeur, ("aucun document joint" if int(str(valeur), 16) == 0
                            else "empreinte SHA-256 du document privé (le fichier reste hors chaîne)")
        if nom.lower().startswith("nouvelleempreinte") or nom == "empreinteDonnees":
            return valeur, "empreinte globale du passeport (chaînée avec la précédente)"
        if nom == "empreinteActeCession":
            return valeur, "empreinte SHA-256 de l'acte de cession"
        if "ilometrage" in nom:
            return valeur, f"{valeur} km"
        if nom == "expiration":
            return valeur, _date(valeur)
        if nom == "indexEvenement":
            return valeur, f"n° {valeur} dans l'historique du véhicule"
        return valeur, ""


def _date(timestamp):
    try:
        return datetime.fromtimestamp(int(timestamp), dt_timezone.utc).astimezone().strftime("%d/%m/%Y %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def _decoder_transaction(tx, recu, annuaire):
    entree = tx.get("input") or "0x"
    if not tx.get("to"):
        fonction = {"nom": "Déploiement du contrat", "signature": "constructor()", "parametres": []}
    else:
        sig = SELECTEURS.get(entree[:10])
        if sig:
            libelle, noms = FONCTIONS[sig]
            valeurs = _decoder_parametres(_types(sig), entree[10:])
            parametres = []
            for nom, type_, valeur in zip(noms, _types(sig), valeurs):
                if isinstance(valeur, list):
                    elements = [annuaire.interpreter(nom.rstrip("s"), type_[:-2], v) for v in valeur]
                    parametres.append({"nom": nom, "type": type_, "liste": elements})
                else:
                    v, sens = annuaire.interpreter(nom, type_, valeur)
                    parametres.append({"nom": nom, "type": type_, "valeur": v, "sens": sens})
            fonction = {"nom": libelle, "signature": sig, "selecteur": entree[:10], "parametres": parametres}
        else:
            fonction = {"nom": "Appel inconnu", "signature": entree[:10], "parametres": []}

    evenements = []
    for log in (recu or {}).get("logs", []):
        topics = log.get("topics", [])
        sig = TOPICS.get(topics[0].lower()) if topics else None
        if not sig:
            continue
        libelle, champs = EVENEMENTS[sig]
        indexes = iter(topics[1:])
        donnees = (log.get("data") or "0x").removeprefix("0x")
        mots = [donnees[i:i + 64] for i in range(0, len(donnees), 64)]
        position = 0
        valeurs = []
        for nom, type_, indexe in champs:
            if indexe:
                brut = next(indexes).removeprefix("0x")
            else:
                brut = mots[position]
                position += 1
            v, sens = annuaire.interpreter(nom, type_, _decoder_statique(type_, brut))
            valeurs.append({"nom": nom, "type": type_, "indexe": indexe, "valeur": v, "sens": sens})
        evenements.append({"nom": libelle, "signature": sig, "topic": topics[0], "champs": valeurs})

    sig = fonction.get("signature", "")
    if not tx.get("to"):
        categorie = "deploiement"
    elif "Role" in sig or "Administration" in sig:
        categorie = "role"
    elif sig.startswith("ajouterEvenement"):
        categorie = "evenement"
    elif "Transfert" in sig:
        categorie = "cession"
    else:
        categorie = "passeport"
    vehicule = next((p["sens"].split("→ ", 1)[-1] for p in fonction["parametres"]
                     if p.get("nom") == "idVehicule"), "")
    detail = next((p["sens"] for p in fonction["parametres"] if p.get("nom") in ("typeEvenement", "role")), "")
    return {
        "categorie": categorie,
        "vehicule": vehicule,
        "detail": detail,
        "nb_lot": next((len(p["liste"]) for p in fonction["parametres"] if p.get("liste")), 0),
        "hash": tx["hash"],
        "de": annuaire.adresse(tx.get("from")),
        "vers": annuaire.adresse(tx.get("to")) if tx.get("to") else None,
        "contrat_cree": (recu or {}).get("contractAddress"),
        "nonce": int(tx.get("nonce", "0x0"), 16),
        "gaz": int((recu or {}).get("gasUsed", "0x0"), 16),
        "statut": int((recu or {}).get("status", "0x0"), 16) == 1,
        "fonction": fonction,
        "evenements": evenements,
        "taille_donnees": max(0, (len(entree) - 2) // 2),
    }


def blocs(annuaire):
    dernier = int(rpc("eth_blockNumber", []), 16)
    resultat = []
    for numero in range(dernier, max(-1, dernier - MAX_BLOCS), -1):
        bloc = rpc("eth_getBlockByNumber", [hex(numero), True])
        if not bloc:
            continue
        transactions = []
        for tx in bloc.get("transactions", []):
            recu = rpc("eth_getTransactionReceipt", [tx["hash"]])
            transactions.append(_decoder_transaction(tx, recu, annuaire))
        resultat.append({
            "numero": numero,
            "hash": bloc["hash"],
            "parent": bloc["parentHash"],
            "date": _date(int(bloc["timestamp"], 16)),
            "transactions": transactions,
        })
    return dernier, resultat


def acteurs(annuaire):
    lignes = []
    for adresse, u in sorted(annuaire.comptes.items(), key=lambda item: item[1].pk):
        roles = []
        for role_id in (2, 3, 4, 5):
            reponse = appel("verifierRole(address,uint8)", adresse, role_id)
            if reponse and int(reponse[0], 16):
                roles.append(ROLES[role_id])
        solde = rpc("eth_getBalance", [adresse, "latest"])
        nonce = rpc("eth_getTransactionCount", [adresse, "latest"])
        lignes.append({
            "utilisateur": u, "adresse": adresse,
            "roles_chaine": roles,
            "solde": round(int(solde or "0x0", 16) / 10 ** 18, 4),
            "transactions": int(nonce or "0x0", 16),
            "est_admin_contrat": adresse == annuaire.admin,
        })
    return lignes


def passeports(annuaire):
    resultat = []
    for id_hex, v in annuaire.vehicules.items():
        etat = appel("recupererVehicule(bytes32)", id_hex)
        fiche = {"voiture": v, "id": id_hex, "existe": etat is not None, "historique": []}
        if etat:
            fiche.update({
                "proprietaire": annuaire.adresse(_adresse(etat[0])),
                "empreinte_chaine": etat[1],
                "empreinte_django": v.empreinte_identite,
                "concordance": etat[1].lower() == (v.empreinte_identite or "").lower(),
                "creation": _date(int(etat[2], 16)),
                "maj": _date(int(etat[3], 16)),
                "kilometrage": int(etat[4], 16),
            })
            nombre = appel("nombreEvenements(bytes32)", id_hex)
            for index in range(int(nombre[0], 16) if nombre else 0):
                e = appel("recupererEvenement(bytes32,uint256)", id_hex, index)
                if not e:
                    continue
                type_id = int(e[0], 16)
                django = annuaire.evenements.get(e[1].lower())
                fiche["historique"].append({
                    "index": index,
                    "type": TYPES_EVENEMENT.get(type_id, "?"),
                    "empreinte": e[1],
                    "document": None if int(e[2], 16) == 0 else e[2],
                    "date": _date(int(e[3], 16)),
                    "auteur": annuaire.adresse(_adresse(e[4])),
                    "kilometrage": int(e[5], 16),
                    "django": django,
                })
        resultat.append(fiche)
    resultat.sort(key=lambda f: f["voiture"].pk)
    return resultat


def empreinte_canonique(valeur):
    """Même calcul que l'application : JSON trié, compact, puis SHA-256."""
    contenu = json.dumps(valeur, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return contenu, hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def demonstration(voiture, saisie):
    """Recalcule l'empreinte d'identité et la fait vérifier par le contrat.

    `saisie` peut modifier les valeurs pour simuler une falsification.
    """
    id_hex = hashlib.sha256(voiture.vin.strip().upper().encode("ascii")).hexdigest()
    creation = appel("recupererEvenement(bytes32,uint256)", id_hex, 0)
    if not creation:
        return {"disponible": False}
    km_creation = int(creation[5], 16)
    originales = {"annee": voiture.annee, "kilometrage": km_creation,
                  "marque": voiture.marque, "modele": voiture.modele, "vin": voiture.vin}
    donnees = dict(originales)
    for champ in ("marque", "modele", "vin"):
        if saisie.get(champ) not in (None, ""):
            donnees[champ] = saisie[champ]
    for champ in ("annee", "kilometrage"):
        if saisie.get(champ) not in (None, ""):
            try:
                donnees[champ] = int(saisie[champ])
            except ValueError:
                pass
    json_canonique, empreinte = empreinte_canonique(donnees)
    verdict = appel("verifierEmpreinteEvenement(bytes32,uint256,bytes32)", id_hex, 0, empreinte)

    # Chaîne des empreintes globales : création -> événement 1 -> événement 2 ...
    evenements_django = {e.empreinte_sha256.lower(): e for e in voiture.evenements.all()}
    chaine = [{"index": 0, "type": "Création", "empreinte": "0x" + creation[1],
               "kilometrage": km_creation, "globale": "0x" + creation[1], "date": _date(int(creation[3], 16))}]
    nombre = appel("nombreEvenements(bytes32)", id_hex)
    for index in range(1, int(nombre[0], 16) if nombre else 1):
        e = appel("recupererEvenement(bytes32,uint256)", id_hex, index)
        if not e:
            continue
        django = evenements_django.get(e[1].lower())
        chaine.append({
            "index": index, "type": TYPES_EVENEMENT.get(int(e[0], 16), "?"),
            "empreinte": "0x" + e[1], "kilometrage": int(e[5], 16), "date": _date(int(e[3], 16)),
            "globale": ("0x" + django.empreinte_globale_apres) if django and django.empreinte_globale_apres else None,
        })
    etat = appel("recupererVehicule(bytes32)", id_hex)

    calcule = empreinte
    grave = creation[1]
    return {
        "disponible": True,
        "vin_hash_entree": voiture.vin.strip().upper(),
        "id_vehicule": "0x" + id_hex,
        "donnees": donnees,
        "modifiees": [c for c in donnees if donnees[c] != originales[c]],
        "json": json_canonique,
        "empreinte": "0x" + empreinte,
        "empreinte_chaine": "0x" + creation[1],
        # Comparaison caractère par caractère pour la visualisation.
        "diff": [(a, a == b) for a, b in zip(calcule, grave)],
        "differences": sum(1 for a, b in zip(calcule, grave) if a != b),
        "valide": bool(verdict and int(verdict[0], 16)),
        "appel": f"verifierEmpreinteEvenement(idVehicule, 0, 0x{empreinte[:8]}…)",
        "chaine": chaine,
        "globale_actuelle": ("0x" + etat[1]) if etat else None,
    }


def reseau():
    client = rpc("web3_clientVersion", []) or ""
    return {
        "client": client.split("/")[0] + " " + (client.split("/")[1] if "/" in client else ""),
        "bloc": int(rpc("eth_blockNumber", []), 16),
        "passeports": Voiture.objects.filter(certifie_sur_chaine=True).count(),
        "chain_id": int(rpc("eth_chainId", []), 16),
        "contrat": settings.BLOCKCHAIN_CONTRACT_ADDRESS,
        "code_present": rpc("eth_getCode", [settings.BLOCKCHAIN_CONTRACT_ADDRESS, "latest"]) not in (None, "0x", "0x0"),
    }
