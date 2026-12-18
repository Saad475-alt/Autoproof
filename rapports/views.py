from datetime import date, datetime
from functools import partial
import hashlib
import ipaddress
from io import BytesIO
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.sax.saxutils import escape

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_GET
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.platypus import (
    Image as PDFImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)
from PIL import Image as PILImage, UnidentifiedImageError

from gestionUtilisateur.models import EvenementVehicule, Voiture
from voitures.explorateur import NoeudIndisponible, appel
from voitures.models import JournalVoiture, ReleveKilometrage
from voitures.qr import lien_passeport
from voitures.roles import accessibles


MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 20_000_000
LARGEUR = 174 * mm  # largeur utile d'une page A4 avec marges de 18 mm

BLEU_NUIT = colors.HexColor("#18324b")
GRIS_TEXTE = colors.HexColor("#5b6b7a")
GRIS_FOND = colors.HexColor("#f2f5f7")
BORDURE = colors.HexColor("#d8e0e6")
TONS = {  # (texte, fond)
    "ok": (colors.HexColor("#166534"), colors.HexColor("#dcfce7")),
    "alerte": (colors.HexColor("#92400e"), colors.HexColor("#fef3c7")),
    "erreur": (colors.HexColor("#991b1b"), colors.HexColor("#fee2e2")),
    "neutre": (colors.HexColor("#334155"), colors.HexColor("#eef2f6")),
}


# ---------------------------------------------------------------- photo -----

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _photo_depuis_url(url):
    """Récupère une image publique sans suivre de redirection ni accepter d'hôte privé."""
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        if parsed.port and parsed.port not in {80, 443}:
            return None
        try:
            addresses = [ipaddress.ip_address(parsed.hostname)]
        except ValueError:
            addresses = [
                ipaddress.ip_address(info[4][0])
                for info in socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            ]
        if not addresses or any(not address.is_global for address in addresses):
            return None

        request = Request(url, headers={"User-Agent": "AutoProof-report/1.0", "Accept": "image/*"})
        opener = build_opener(_NoRedirect())
        with opener.open(request, timeout=3) as response:
            content_type = response.headers.get_content_type()
            if not content_type.startswith("image/"):
                return None
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_PHOTO_BYTES:
                return None
            raw = response.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            return None

        with PILImage.open(BytesIO(raw)) as source:
            if source.width * source.height > MAX_PHOTO_PIXELS:
                return None
            source.verify()
        with PILImage.open(BytesIO(raw)) as source:
            source.thumbnail((1800, 1200))
            if source.mode in ("RGBA", "LA") or "transparency" in source.info:
                rgba = source.convert("RGBA")
                background = PILImage.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = source.convert("RGB")
            output = BytesIO()
            image.save(output, format="JPEG", quality=86, optimize=True)
            return output.getvalue()
    except (OSError, ValueError, URLError, HTTPError, UnidentifiedImageError, socket.gaierror):
        return None


def _qr_code(request, voiture):
    try:
        import qrcode
    except ImportError:
        return None
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=6, border=1)
    qr.add_data(lien_passeport(request, voiture))
    qr.make(fit=True)
    flux = BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(flux, format="PNG")
    flux.seek(0)
    return flux


# --------------------------------------------------------------- textes -----

def _reparer(texte):
    """Répare un texte enregistré avec un mauvais encodage (ex. « AccÃ¨s » -> « Accès »)."""
    if isinstance(texte, str) and ("Ã" in texte or "â€" in texte):
        try:
            return texte.encode("cp1252").decode("utf-8")
        except UnicodeError:
            pass
    return texte


def _valeur(value):
    if value is None or value == "":
        return "Non renseigné"
    if isinstance(value, datetime):
        return (timezone.localtime(value) if timezone.is_aware(value) else value).strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return _reparer(str(value))


def _sur(texte):
    """Échappe pour le mini-HTML de reportlab et limite aux caractères des polices standard."""
    return escape(_valeur(texte)).encode("cp1252", "replace").decode("cp1252").replace("\n", "<br/>")


def _p(value, style):
    return Paragraph(_sur(value), style)


def _court(valeur, debut=10, fin=6):
    if not valeur:
        return "—"
    valeur = str(valeur)
    return valeur if len(valeur) <= debut + fin + 1 else f"{valeur[:debut]}…{valeur[-fin:]}"


def _majuscule(texte):
    texte = texte or ""
    return texte[:1].upper() + texte[1:]


def _personne(utilisateur, avec_adresse=False):
    if not utilisateur:
        return "Non attribué"
    morceaux = [utilisateur.get_full_name() or utilisateur.username, utilisateur.get_role_display()]
    if utilisateur.organisation_id:
        morceaux.append(utilisateur.organisation.nom)
    if avec_adresse and utilisateur.adresse_blockchain:
        morceaux.append(_court(utilisateur.adresse_blockchain, 8, 6))
    return " · ".join(filter(None, morceaux))


# ----------------------------------------------------------- blockchain -----

def _verifier_sur_chaine(voiture, evenements):
    """Interroge le contrat en lecture : le passeport existe-t-il, et chaque preuve y est-elle gravée ?"""
    resultat = {"noeud": True, "present": False, "id": None, "globale": None, "km": None,
                "proprietaire": None, "evenements": {}}
    if not voiture.vin:
        return resultat
    id_hex = hashlib.sha256(voiture.vin.strip().upper().encode("ascii", "ignore")).hexdigest()
    resultat["id"] = "0x" + id_hex
    try:
        etat = appel("recupererVehicule(bytes32)", id_hex)
        if not etat:
            return resultat
        resultat.update(present=True, globale=etat[1], km=int(etat[4], 16), proprietaire="0x" + etat[0][-40:])
        for evenement in evenements:
            empreinte = (evenement.empreinte_sha256 or "").lower().removeprefix("0x")
            if evenement.confirme_sur_chaine and evenement.index_chaine is not None and len(empreinte) == 64:
                verdict = appel("verifierEmpreinteEvenement(bytes32,uint256,bytes32)",
                                id_hex, evenement.index_chaine, empreinte)
                resultat["evenements"][evenement.pk] = bool(verdict and int(verdict[0], 16))
    except (NoeudIndisponible, ValueError, TypeError):
        resultat["noeud"] = False
    return resultat


def _etat_evenement(evenement, chaine):
    """(libellé, ton) de la preuve d'un événement."""
    if not evenement.confirme_sur_chaine:
        return "Non confirmé", "neutre"
    if not chaine["noeud"]:
        return "Non vérifiable (nœud injoignable)", "alerte"
    if not chaine["present"]:
        return "Passeport absent de la chaîne", "erreur"
    if chaine["evenements"].get(evenement.pk):
        return "Vérifiée sur la blockchain", "ok"
    return "Introuvable sur la chaîne actuelle", "erreur"


# ---------------------------------------------------------- mise en page -----

def _styles():
    base = getSampleStyleSheet()
    s = {
        "titre": ParagraphStyle("titre", parent=base["Title"], fontName="Helvetica-Bold", fontSize=21,
                                leading=25, textColor=BLEU_NUIT, alignment=TA_LEFT, spaceAfter=2),
        "surtitre": ParagraphStyle("surtitre", fontName="Helvetica-Bold", fontSize=8, leading=10,
                                   textColor=GRIS_TEXTE),
        "sous_titre": ParagraphStyle("sous_titre", fontName="Helvetica", fontSize=10, leading=13,
                                     textColor=GRIS_TEXTE),
        "section": ParagraphStyle("section", fontName="Helvetica-Bold", fontSize=13, leading=16,
                                  textColor=BLEU_NUIT, spaceBefore=14, spaceAfter=6, keepWithNext=1),
        "texte": ParagraphStyle("texte", fontName="Helvetica", fontSize=8.5, leading=11.5, textColor=colors.black),
        "note": ParagraphStyle("note", fontName="Helvetica-Oblique", fontSize=7.5, leading=10, textColor=GRIS_TEXTE),
        "cellule": ParagraphStyle("cellule", fontName="Helvetica", fontSize=8, leading=10.5, wordWrap="CJK"),
        "entete": ParagraphStyle("entete", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.white),
        "libelle": ParagraphStyle("libelle", fontName="Helvetica", fontSize=7, leading=9, textColor=GRIS_TEXTE),
        "valeur": ParagraphStyle("valeur", fontName="Helvetica-Bold", fontSize=9, leading=11.5),
        "mono": ParagraphStyle("mono", fontName="Courier", fontSize=7.5, leading=9.5, wordWrap="CJK"),
        "carte_valeur": ParagraphStyle("carte_valeur", fontName="Helvetica-Bold", fontSize=10.5, leading=13),
        "centre": ParagraphStyle("centre", fontName="Helvetica", fontSize=6.5, leading=8,
                                 textColor=GRIS_TEXTE, alignment=TA_CENTER),
    }
    return s


def _section(numero, titre, s):
    return Paragraph(f"{numero}. {escape(titre)}" if numero else escape(titre), s["section"])


def _tableau(lignes, s, largeurs, styles_sup=()):
    """Tableau avec ligne d'en-tête bleu nuit ; les cellules peuvent être des textes ou des flowables."""
    donnees = [[_p(c, s["entete"]) for c in lignes[0]]]
    for ligne in lignes[1:]:
        donnees.append([c if hasattr(c, "wrapOn") else _p(c, s["cellule"]) for c in ligne])
    table = Table(donnees, colWidths=largeurs, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BLEU_NUIT),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, GRIS_FOND]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDURE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        *styles_sup,
    ]))
    return table


def _grille(paires, s, colonnes=2):
    """Fiche « libellé / valeur » sur plusieurs colonnes, plus compacte qu'un tableau à deux colonnes."""
    cellules = [[_p(libelle, s["libelle"]), _p(valeur, s["valeur"])] for libelle, valeur in paires]
    while len(cellules) % colonnes:
        cellules.append(["", ""])
    largeur = LARGEUR / colonnes
    lignes = [cellules[i:i + colonnes] for i in range(0, len(cellules), colonnes)]
    donnees = [[bloc for cellule in ligne for bloc in [cellule]] for ligne in lignes]
    table = Table(donnees, colWidths=[largeur] * colonnes, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDURE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _badge(texte, ton, s):
    couleur = TONS[ton][0].hexval().replace("0x", "#")
    return Paragraph(f'<font color="{couleur}"><b>{_sur(texte)}</b></font>', s["cellule"])


def _carte(libelle, valeur, note, ton, s):
    couleur = TONS[ton][0].hexval().replace("0x", "#")
    return [
        _p(libelle.upper(), s["libelle"]),
        Paragraph(f'<font color="{couleur}">{_sur(valeur)}</font>', s["carte_valeur"]),
        _p(note, s["note"]),
    ]


def _bilan(cartes, s):
    table = Table([[c for c, _ in cartes]], colWidths=[LARGEUR / len(cartes)] * len(cartes), hAlign="LEFT")
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
             ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
             ("LINEAFTER", (0, 0), (-2, 0), 3, colors.white)]
    for i, (_, ton) in enumerate(cartes):
        style += [("BACKGROUND", (i, 0), (i, 0), TONS[ton][1]),
                  ("LINEABOVE", (i, 0), (i, 0), 2.5, TONS[ton][0])]
    table.setStyle(TableStyle(style))
    return table


def _graphique_kilometrage(points):
    """Courbe du kilométrage dans le temps (points = [(datetime, km)])."""
    largeur, hauteur = LARGEUR, 52 * mm
    gauche, bas, droite, haut = 16 * mm, 9 * mm, 4 * mm, 5 * mm
    dessin = Drawing(largeur, hauteur)
    kms = [km for _, km in points]
    km_max = max(kms) or 1
    pas = max(1, 10 ** (len(str(int(km_max))) - 1))
    km_max = ((km_max // pas) + 1) * pas
    temps = [d.timestamp() for d, _ in points]
    t_min, t_max = min(temps), max(temps)

    def x(i):
        if t_max == t_min:
            return gauche + (largeur - gauche - droite) * (i / max(1, len(points) - 1))
        return gauche + (largeur - gauche - droite) * (temps[i] - t_min) / (t_max - t_min)

    def y(km):
        return bas + (hauteur - bas - haut) * km / km_max

    for k in range(5):
        valeur = km_max * k / 4
        dessin.add(Line(gauche, y(valeur), largeur - droite, y(valeur), strokeColor=BORDURE, strokeWidth=0.5))
        dessin.add(String(gauche - 2, y(valeur) - 2.5, f"{int(valeur):,}".replace(",", " ") + " km",
                          fontName="Helvetica", fontSize=6.5, fillColor=GRIS_TEXTE, textAnchor="end"))
    coords = []
    for i, (_, km) in enumerate(points):
        coords += [x(i), y(km)]
    dessin.add(PolyLine(coords, strokeColor=colors.HexColor("#2563eb"), strokeWidth=1.6))
    precedent = None
    for i, (moment, km) in enumerate(points):
        baisse = precedent is not None and km < precedent
        dessin.add(Circle(x(i), y(km), 2.6, fillColor=colors.HexColor("#dc2626") if baisse else colors.HexColor("#2563eb"),
                          strokeColor=colors.white, strokeWidth=0.8))
        precedent = km
    for i in sorted({0, len(points) - 1}):
        moment = timezone.localtime(points[i][0]) if timezone.is_aware(points[i][0]) else points[i][0]
        dessin.add(String(x(i), 1.5 * mm, moment.strftime("%d/%m/%Y"), fontName="Helvetica", fontSize=6.5,
                          fillColor=GRIS_TEXTE, textAnchor="start" if i == 0 else "end"))
    return dessin


class _CanvasNumerote(pdf_canvas.Canvas):
    """Dessine en-tête et pied de page, avec « Page x / y » (le total n'est connu qu'à la fin)."""

    def __init__(self, *args, entete="", pied="", **kwargs):
        super().__init__(*args, **kwargs)
        self._entete, self._pied, self._pages = entete, pied, []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for etat in self._pages:
            self.__dict__.update(etat)
            self._decorer(total)
            super().showPage()
        super().save()

    def _decorer(self, total):
        largeur, hauteur = A4
        self.saveState()
        self.setFillColor(BLEU_NUIT)
        self.rect(0, hauteur - 9 * mm, largeur, 9 * mm, stroke=0, fill=1)
        self.setFillColor(colors.white)
        self.setFont("Helvetica-Bold", 8)
        self.drawString(18 * mm, hauteur - 5.8 * mm, "AUTOPROOF  ·  Passeport véhicule")
        self.setFont("Helvetica", 8)
        self.drawRightString(largeur - 18 * mm, hauteur - 5.8 * mm, self._entete)
        self.setStrokeColor(BORDURE)
        self.line(18 * mm, 12 * mm, largeur - 18 * mm, 12 * mm)
        self.setFillColor(GRIS_TEXTE)
        self.setFont("Helvetica", 7)
        self.drawString(18 * mm, 8 * mm, self._pied)
        self.drawRightString(largeur - 18 * mm, 8 * mm, f"Page {self._pageNumber} / {total}")
        self.restoreState()


def _cp1252(texte):
    return (texte or "").encode("cp1252", "replace").decode("cp1252")


# ------------------------------------------------------------------ vue -----

@login_required
@require_GET
def rapport_vehicule_pdf(request, pk):
    user = request.user
    # Même règle que la page du véhicule : quiconque peut consulter le passeport peut télécharger
    # son rapport (passeport certifié : tout compte actif ; brouillon : administrateur, propriétaire,
    # créateur ou bénéficiaire d'un partage valide).
    voiture = get_object_or_404(
        accessibles(user).select_related("proprietaire__organisation", "enregistre_par__organisation"), pk=pk,
    )

    s = _styles()
    maintenant = timezone.now()
    evenements = list(EvenementVehicule.objects.filter(voiture=voiture)
                      .select_related("auteur__organisation").order_by("date_creation", "pk"))
    releves = list(ReleveKilometrage.objects.filter(voiture=voiture).select_related("auteur").order_by("date", "pk"))
    transferts = list(voiture.transferts.select_related(
        "ancien_proprietaire__organisation", "nouveau_proprietaire__organisation").order_by("date_creation", "pk"))
    journal = list(JournalVoiture.objects.filter(voiture=voiture).select_related("auteur").order_by("date", "pk"))
    chaine = _verifier_sur_chaine(voiture, evenements) if voiture.certifie_sur_chaine else None

    nom = " ".join(filter(None, [_majuscule(voiture.marque), _majuscule(voiture.modele), str(voiture.annee or "")]))
    story = []

    # ---- En-tête : titre + QR code
    titre = [
        Paragraph("RAPPORT COMPLET DU VÉHICULE", s["surtitre"]),
        _p(nom or "Véhicule", s["titre"]),
        _p(f"VIN {voiture.vin or '—'}   ·   Immatriculation {voiture.immatriculation or '—'}", s["sous_titre"]),
        Spacer(1, 2 * mm),
        _p(f"Généré le {_valeur(maintenant)} pour {user.get_full_name() or user.username}. "
           "Les informations reflètent la base AutoProof et la blockchain au moment du téléchargement.", s["note"]),
    ]
    qr = _qr_code(request, voiture)
    if qr:
        bloc_qr = [PDFImage(qr, width=26 * mm, height=26 * mm), _p("Scanner pour ouvrir le passeport", s["centre"])]
        entete = Table([[titre, bloc_qr]], colWidths=[LARGEUR - 32 * mm, 32 * mm], hAlign="LEFT")
    else:
        entete = Table([[titre]], colWidths=[LARGEUR], hAlign="LEFT")
    entete.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("ALIGN", (-1, 0), (-1, 0), "CENTER")]))
    story += [Spacer(1, 2 * mm), entete, Spacer(1, 5 * mm)]

    # ---- Bilan de confiance
    if chaine is None:
        carte_passeport = (_carte("Passeport blockchain", "Non certifié", "Pas encore enregistré sur la blockchain.", "neutre", s), "neutre")
    elif not chaine["noeud"]:
        carte_passeport = (_carte("Passeport blockchain", "Non vérifiable", "Le nœud blockchain ne répond pas.", "alerte", s), "alerte")
    elif not chaine["present"]:
        carte_passeport = (_carte("Passeport blockchain", "Absent de la chaîne", "Certifié dans AutoProof mais introuvable sur ce réseau : à restaurer.", "erreur", s), "erreur")
    elif (chaine["globale"] or "").lower() == (voiture.empreinte_identite or "").lower().removeprefix("0x"):
        carte_passeport = (_carte("Passeport blockchain", "Certifié", "L'empreinte enregistrée correspond à la blockchain.", "ok", s), "ok")
    else:
        carte_passeport = (_carte("Passeport blockchain", "Écart détecté", "L'empreinte de la base diffère de celle gravée sur la chaîne.", "alerte", s), "alerte")

    confirmes = [e for e in evenements if e.confirme_sur_chaine]
    if not evenements:
        carte_evenements = (_carte("Historique", "Aucun événement", "Aucune intervention déclarée.", "neutre", s), "neutre")
    else:
        verifies = sum(1 for e in confirmes if chaine and chaine["evenements"].get(e.pk))
        if chaine and chaine["noeud"] and chaine["present"]:
            ton = "ok" if verifies == len(evenements) else "alerte"
            carte_evenements = (_carte("Historique", f"{verifies} / {len(evenements)} vérifiés",
                                       "Preuves retrouvées sur la blockchain.", ton, s), ton)
        else:
            carte_evenements = (_carte("Historique", f"{len(evenements)} événement(s)",
                                       f"{len(confirmes)} confirmé(s) à l'enregistrement, non revérifiés.", "alerte", s), "alerte")

    points = []
    for e in evenements:
        km = e.kilometrage_chaine or e.kilometrage
        if km is not None:
            points.append((e.date_creation, km))
    for r in releves:
        if not any(abs((d - r.date).total_seconds()) < 120 and km == r.valeur for d, km in points):
            points.append((r.date, r.valeur))
    points.sort(key=lambda p: p[0])
    baisses = [(points[i - 1][1], points[i][1]) for i in range(1, len(points)) if points[i][1] < points[i - 1][1]]
    if not points:
        carte_km = (_carte("Kilométrage", f"{voiture.kilometrage} km", "Aucun relevé enregistré.", "neutre", s), "neutre")
    elif baisses:
        carte_km = (_carte("Kilométrage", "Baisse détectée",
                           f"{baisses[0][0]} km puis {baisses[0][1]} km.", "erreur", s), "erreur")
    else:
        carte_km = (_carte("Kilométrage", f"{voiture.kilometrage} km",
                           f"Cohérent sur {len(points)} relevé(s).", "ok", s), "ok")

    cessions = [t for t in transferts]
    carte_proprio = (_carte("Propriétaire", voiture.proprietaire.get_full_name() or voiture.proprietaire.username
                            if voiture.proprietaire else "Non attribué",
                            f"{len(cessions)} cession(s) enregistrée(s).", "neutre", s), "neutre")

    story += [_bilan([carte_passeport, carte_evenements, carte_km, carte_proprio], s), Spacer(1, 3 * mm)]

    # ---- 1. Fiche
    photo = _photo_depuis_url(voiture.image_url) if voiture.image_url else None
    story.append(_section(1, "Fiche du véhicule", s))
    if photo:
        image = PDFImage(BytesIO(photo), width=LARGEUR, height=62 * mm, kind="proportional")
        story += [image, Spacer(1, 3 * mm)]
    fiche = [
        ("VIN", voiture.vin), ("Immatriculation", voiture.immatriculation),
        ("Marque", _majuscule(voiture.marque)), ("Modèle", _majuscule(voiture.modele)),
        ("Année", voiture.annee), ("Première mise en circulation", voiture.premiere_circulation),
        ("Couleur", voiture.couleur), ("Carburant", _majuscule(voiture.carburant)),
        ("Motorisation", voiture.motorisation), ("Kilométrage actuel", f"{voiture.kilometrage} km"),
        ("Statut", voiture.get_statut_display()), ("État du dossier", voiture.get_dossier_statut_display()),
        ("Complétude de la fiche", f"{voiture.completude} %"),
        ("Prix", f"{voiture.prix} €" if voiture.prix else None),
        ("Passeport créé le", voiture.date_ajout), ("Fiche modifiée le", voiture.date_modification),
        ("Créateur du passeport", _personne(voiture.enregistre_par)),
        ("Propriétaire actuel", _personne(voiture.proprietaire)),
    ]
    story.append(_grille(fiche, s))
    if voiture.description:
        story += [Spacer(1, 2 * mm), _p(f"Notes : {voiture.description}", s["texte"])]

    # ---- 2. Kilométrage
    story.append(_section(2, "Évolution du kilométrage", s))
    if len(points) >= 2:
        story += [_graphique_kilometrage(points),
                  _p("Chaque point est un relevé ou une intervention ; un point rouge signale une baisse.", s["note"]),
                  Spacer(1, 3 * mm)]
    lignes = [["Date", "Kilométrage", "Relevé par", "Transaction"]]
    lignes += [[r.date, f"{r.valeur} km", r.auteur or "Système", _court(r.transaction_hash)] for r in releves]
    if len(lignes) == 1:
        lignes.append(["—", "Aucun relevé", "—", "—"])
    story.append(_tableau(lignes, s, [36 * mm, 30 * mm, 60 * mm, 48 * mm]))

    # ---- 3. Événements
    story.append(_section(3, "Historique des interventions", s))
    lignes = [["Date", "Type / auteur", "Km", "Description", "Preuve blockchain"]]
    styles_sup = []
    for i, e in enumerate(evenements, start=1):
        libelle, ton = _etat_evenement(e, chaine or {"noeud": True, "present": False, "evenements": {}})
        km = e.kilometrage_chaine or e.kilometrage
        lignes.append([e.date_creation, f"{e.get_type_evenement_display()}\n{_personne(e.auteur)}",
                       f"{km} km" if km is not None else None, e.description, _badge(libelle, ton, s)])
        styles_sup.append(("BACKGROUND", (4, i), (4, i), TONS[ton][1]))
    if len(lignes) == 1:
        lignes.append(["—", "Aucun événement", "—", "—", "—"])
    story.append(_tableau(lignes, s, [24 * mm, 42 * mm, 20 * mm, 52 * mm, 36 * mm], styles_sup))

    # ---- 4. Propriété
    story.append(_section(4, "Propriété et cessions", s))
    lignes = [["Date", "Ancien propriétaire", "Nouveau propriétaire", "Statut"]]
    for t in transferts:
        lignes.append([t.date_finalisation or t.date_creation, _personne(t.ancien_proprietaire),
                       _personne(t.nouveau_proprietaire), t.get_statut_display()])
    if not transferts:
        lignes.append([voiture.date_ajout, "—", _personne(voiture.proprietaire) if voiture.proprietaire else "Non attribué",
                       "Propriétaire initial, aucune cession"])
    story.append(_tableau(lignes, s, [28 * mm, 52 * mm, 52 * mm, 42 * mm]))

    # ---- 6. Journal
    story.append(_section(5, "Journal des modifications", s))
    lignes = [["Date", "Action", "Auteur", "Changements"]]
    for entree in journal:
        details = []
        for cle, valeur in (entree.changements or {}).items():
            champ = _majuscule(_reparer(str(cle)).replace("_", " "))
            if isinstance(valeur, dict):
                avant, apres = _reparer(str(valeur.get("avant") or "")), _reparer(str(valeur.get("apres") or ""))
                details.append(f"{champ} : {avant or '—'}  >  {apres or '—'}")
            else:
                details.append(f"{champ} : {_reparer(str(valeur))}")
        lignes.append([entree.date, _majuscule(entree.action), entree.auteur or "Système", "\n".join(details) or None])
    if len(lignes) == 1:
        lignes.append(["—", "Aucune modification", "—", "—"])
    story.append(_tableau(lignes, s, [30 * mm, 22 * mm, 34 * mm, 88 * mm]))

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=16 * mm, bottomMargin=17 * mm,
        title=f"Rapport véhicule {voiture.vin or voiture.pk}", author="AutoProof",
    )
    doc.build(story, canvasmaker=partial(
        _CanvasNumerote,
        entete=_cp1252(f"{nom} · VIN {voiture.vin or '—'}"),
        pied=_cp1252(f"Document confidentiel — données personnelles. Généré le {_valeur(maintenant)}."),
    ))
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    filename = slugify(f"rapport-{voiture.marque}-{voiture.modele}-{voiture.vin or voiture.pk}") or f"rapport-vehicule-{pk}"
    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response
