from urllib.parse import urlsplit
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse


def lien_passeport(request, voiture):
    chemin = reverse('voitures:ouvrir_qr', args=[voiture.identifiant_qr])
    base = settings.QR_PUBLIC_BASE_URL
    if not base:
        return request.build_absolute_uri(chemin)
    p = urlsplit(base)
    if (p.scheme not in ('http', 'https') or not p.netloc or p.username or p.password
        or p.query or p.fragment or p.path not in ('', '/')):
        raise ImproperlyConfigured('QR_PUBLIC_BASE_URL doit être une origine HTTP(S), sans chemin.')
    return base.rstrip('/') + chemin
