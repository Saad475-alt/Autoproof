from django import template

register = template.Library()


@register.filter
def court(valeur, taille=6):
    """0x90f79bf6eb2c…b906 -> 0x90f7…b906 (adresse ou empreinte raccourcie)."""
    texte = str(valeur or "")
    taille = int(taille)
    if len(texte) <= 2 * taille + 3:
        return texte
    return f"{texte[:taille]}…{texte[-4:]}"
