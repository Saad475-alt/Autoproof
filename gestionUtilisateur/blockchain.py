"""Utilities for EVM wallet proof and JSON-RPC receipt checks (no private keys)."""
import json
import urllib.error
import urllib.request

from django.conf import settings


_MASK = (1 << 64) - 1
_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)
_ROT = (
    (0, 36, 3, 41, 18), (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61), (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)


def keccak256(data):
    """Ethereum Keccak-256 (the pre-standardisation padding used by EVM)."""
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    padded.extend(b"\x00" * ((rate - len(padded) % rate) % rate))
    padded[-1] |= 0x80
    state = [0] * 25
    for start in range(0, len(padded), rate):
        block = padded[start:start + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        for rc in _RC:
            c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
            d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & _MASK) for x in range(5)]
            for y in range(5):
                for x in range(5):
                    state[x + 5 * y] ^= d[x]
            b = [0] * 25
            for y in range(5):
                for x in range(5):
                    value = state[x + 5 * y]
                    shift = _ROT[x][y]
                    rotated = ((value << shift) | (value >> (64 - shift if shift else 64))) & _MASK
                    b[y + 5 * ((2 * x + 3 * y) % 5)] = rotated
            for y in range(5):
                for x in range(5):
                    state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y])
            state[0] ^= rc
    return b"".join(lane.to_bytes(8, "little") for lane in state[:rate // 8])[:32]


_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)


def _point_add(left, right):
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if left == right:
        slope = (3 * x1 * x1) * pow(2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow((x2 - x1) % _P, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    return x3, (slope * (x1 - x3) - y1) % _P


def _point_mul(scalar, point):
    result = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def recover_personal_signer(message, signature):
    """Recover the EVM address which signed an EIP-191 personal_sign message."""
    raw = bytes.fromhex(signature.removeprefix("0x"))
    if len(raw) != 65:
        raise ValueError("Signature invalide.")
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:64], "big")
    recovery = raw[64] - 27 if raw[64] >= 27 else raw[64]
    if recovery not in (0, 1, 2, 3) or not (0 < r < _N and 0 < s < _N):
        raise ValueError("Signature invalide.")
    digest = keccak256(
        b"\x19Ethereum Signed Message:\n" + str(len(message)).encode() + message
    )
    x = r + (recovery // 2) * _N
    if x >= _P:
        raise ValueError("Signature invalide.")
    alpha = (pow(x, 3, _P) + 7) % _P
    beta = pow(alpha, (_P + 1) // 4, _P)
    y = beta if beta & 1 == recovery & 1 else _P - beta
    point = (x, y)
    if _point_mul(_N, point) is not None:
        raise ValueError("Signature invalide.")
    z = int.from_bytes(digest, "big")
    public_key = _point_mul(pow(r, -1, _N), _point_add(_point_mul(s, point), _point_mul((-z) % _N, _G)))
    if public_key is None:
        raise ValueError("Signature invalide.")
    address = keccak256(public_key[0].to_bytes(32, "big") + public_key[1].to_bytes(32, "big"))[-20:]
    return "0x" + address.hex()


def contrat_deploye(adresse):
    """Indique si du code existe à cette adresse sur le nœud configuré."""
    rpc_url = getattr(settings, "BLOCKCHAIN_RPC_URL", "")
    if not rpc_url:
        raise RuntimeError("Le service RPC blockchain n’est pas configuré.")
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "eth_getCode", "params": [adresse, "latest"],
    }).encode()
    request = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read())
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError("Le nœud blockchain ne répond pas.") from error
    return result.get("result", "0x") not in ("0x", "0x0", None)


def get_transaction_receipt(transaction_hash):
    rpc_url = getattr(settings, "BLOCKCHAIN_RPC_URL", "")
    if not rpc_url:
        raise RuntimeError("Le service RPC blockchain n’est pas configuré.")
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionReceipt",
        "params": [transaction_hash],
    }).encode()
    request = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read())
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError("Le nœud blockchain ne répond pas.") from error
    if result.get("error"):
        raise RuntimeError("Le nœud blockchain a refusé la requête.")
    return result.get("result")


def get_transaction(transaction_hash):
    rpc_url = getattr(settings, "BLOCKCHAIN_RPC_URL", "")
    if not rpc_url:
        raise RuntimeError("Le service RPC blockchain n’est pas configuré.")
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionByHash",
        "params": [transaction_hash],
    }).encode()
    request = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read())
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError("Le nœud blockchain ne répond pas.") from error
    if result.get("error"):
        raise RuntimeError("Le nœud blockchain a refusé la requête.")
    return result.get("result")


def verifier_recu_evenement(transaction_hash, topic, topics_attendus, data_attendue, emetteur):
    return verifier_recu_evenements(
        transaction_hash, [(topic, topics_attendus, data_attendue)], emetteur
    )


def verifier_recu_evenements(transaction_hash, attendus, emetteur):
    """Vérifie qu'un reçu réussi contient chacun des événements attendus.

    `attendus` est une liste de tuples (topic, topics_attendus, data_attendue).
    Le reçu n'est récupéré qu'une fois, même pour un lot de plusieurs événements.
    """
    receipt = get_transaction_receipt(transaction_hash)
    if not receipt:
        raise ValueError(
            "Transaction introuvable sur le réseau actuel (encore en attente, "
            "ou enregistrée avant une réinitialisation de la blockchain locale)."
        )
    if int(receipt.get("status", "0x0"), 16) != 1:
        raise ValueError("La transaction blockchain a échoué.")
    if emetteur and receipt.get("to", "").lower() != emetteur.lower():
        raise ValueError("La transaction ne cible pas le contrat configuré.")
    logs = [
        (
            [item.lower() for item in log.get("topics", [])],
            log.get("data", "0x").lower(),
        )
        for log in receipt.get("logs", [])
        if not emetteur or log.get("address", "").lower() == emetteur.lower()
    ]
    if emetteur and not logs and not contrat_deploye(emetteur):
        raise ValueError(
            "Aucun contrat n'est déployé à l'adresse configurée sur ce nœud. "
            "Le nœud Hardhat a probablement été redémarré : relancez « npm run deploy:local »."
        )
    for topic, topics_attendus, data_attendue in attendus:
        expected_topics = [
            "0x" + value.hex() for value in [topic, *topics_attendus]
        ]
        if not any(
            topics == expected_topics
            and (data_attendue is None or data == data_attendue.lower())
            for topics, data in logs
        ):
            raise ValueError("La preuve attendue est absente du reçu blockchain.")
    return receipt
