"""Verify wallet-signed vault key rotations. Public keys and signatures only.

A rotation replaces a vault's X25519 encryption key. The vault wallet stays the
same and signs each step, so the API and other users' browsers can both follow
the chain from a key they already trust to the current one.
"""
import json
import re

from eth_account import Account
from eth_account.messages import encode_defunct

from client_document_crypto import decode

MAX_ROTATIONS = 100
FIELDS = {'sequence', 'previous_public_key', 'next_public_key', 'signature'}


def rotation_message(user_id, wallet, rotation):
    return json.dumps(['medilink-vault-key-rotation-v1', user_id, wallet.lower(), rotation['sequence'],
                       rotation['previous_public_key'], rotation['next_public_key']],
                      separators=(',', ':'), ensure_ascii=False)


def validate_rotations(rotations, user_id, wallet, current_key):
    """Return every key in the chain, oldest first. Raise ValueError if any link is invalid."""
    if not isinstance(rotations, list) or len(rotations) > MAX_ROTATIONS:
        raise ValueError('Invalid key rotation history')
    keys = []
    for index, rotation in enumerate(rotations, start=1):
        if not isinstance(rotation, dict) or set(rotation) != FIELDS:
            raise ValueError('Invalid key rotation')
        if type(rotation['sequence']) is not int or rotation['sequence'] != index:
            raise ValueError('Key rotations are out of order')
        decode(rotation['previous_public_key'], 32)
        decode(rotation['next_public_key'], 32)
        if keys and keys[-1] != rotation['previous_public_key']:
            raise ValueError('Key rotations are not linked')
        if not isinstance(rotation['signature'], str) or not re.fullmatch(r'0x[0-9a-fA-F]{130}', rotation['signature']):
            raise ValueError('Invalid key rotation signature')
        signer = Account.recover_message(encode_defunct(text=rotation_message(user_id, wallet, rotation)),
                                         signature=rotation['signature'])
        if signer.lower() != wallet.lower():
            raise ValueError('Invalid key rotation signer')
        keys = keys or [rotation['previous_public_key']]
        keys.append(rotation['next_public_key'])
    if len(set(keys)) != len(keys):
        raise ValueError('A retired key cannot be used again')
    if keys and keys[-1] != current_key:
        raise ValueError('Key rotation history does not end at the current key')
    return keys or [current_key]
