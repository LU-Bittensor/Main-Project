"""API rules for vault key rotation. The fixture is produced by the website's own code."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

import grant_api
from hippius_storage import HippiusDocumentStore
from local_documents import LocalDocumentStore
from test_hippius_storage import FakeAnonymous, FakeCatalog, FakeS3
from vault_rotation import validate_rotations

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/vault_rotation.json').read_text())
OWNER, PEER = FIXTURE['user_id'], FIXTURE['recipient_id']
OUTSIDER = '94816262-e3d1-465b-9945-fb9457fe1fb9'
RECORD = FIXTURE['before']['manifest']['record_id']
OLD_KEY = FIXTURE['rotations'][0]['previous_public_key']
NEW_KEY = FIXTURE['rotations'][0]['next_public_key']
PEER_WALLET = '0x70997970C51812dc3A010C7d01b50e0d17dc79C8'
REWRAPPED = {'envelope': FIXTURE['after']['envelope'], 'shares': FIXTURE['after']['shares']}


def headers(user=OWNER):
    return {'Authorization': 'Bearer ' + user}


def hippius_store():
    catalog = FakeCatalog()
    store = HippiusDocumentStore('https://example.invalid', 'test', catalog=catalog, s3=FakeS3(),
                                 hash_key=b'h'*32, master_key=b'm'*32, namespace='test', anonymous=FakeAnonymous())
    store.request = lambda method, **kw: catalog.table('records', method, **kw)
    return store


@pytest.fixture(params=['local', 'hippius'])
def setup(request, tmp_path, monkeypatch):
    """One encrypted document shared once, both made before the owner rotated."""
    monkeypatch.setenv('SUPABASE_URL', 'https://project.example')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'test-public')
    monkeypatch.setenv('SUPABASE_SECRET_KEY', 'test-secret')
    monkeypatch.setenv('DOCUMENT_STORAGE_BACKEND', request.param)
    monkeypatch.delenv('FAUCET_ADDRESS', raising=False)
    store = LocalDocumentStore(tmp_path) if request.param == 'local' else hippius_store()
    monkeypatch.setattr('hippius_storage.HippiusDocumentStore', lambda *a: store)

    def auth(url, **kwargs):
        user = kwargs['headers']['Authorization'].removeprefix('Bearer ')
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {'id': user})
    monkeypatch.setattr(grant_api.requests, 'get', auth)
    client = grant_api.create_app(data_dir=tmp_path, master_key=b'g'*32).test_client()
    assert enroll(client, OLD_KEY).status_code == 200
    for user, wallet, key in ((PEER, PEER_WALLET, FIXTURE['recipient_public_key']),
                              (OUTSIDER, '0x' + '22'*20, OLD_KEY)):
        assert client.post('/api/enroll', headers=headers(user),
                           json={'evmAddress': wallet, 'x25519PublicKeyB64': key}).status_code == 200
    manifest = FIXTURE['before']['manifest']
    content = b'x' * (manifest['size'] + 28)
    # The API never decrypts, so stand-in ciphertext is enough once its hash is matched.
    info = {'manifest': {**manifest, 'ciphertext_sha256': hashlib.sha256(content).hexdigest()},
            'envelope': FIXTURE['before']['envelope']}
    store.add(OWNER, 'visit.txt', [], 'text/plain', content, identifier=RECORD, client_info=info)
    if request.param == 'local':
        import sqlite3
        with sqlite3.connect(store.path) as db:
            db.execute('UPDATE documents SET client_info=?', (json.dumps({**info, 'manifest': manifest}),))
    else:
        store.catalog.tables['storage_objects'][0]['client_info'] = {**info, 'manifest': manifest}
    store.save_envelope(RECORD, OWNER, PEER, FIXTURE['before']['shares'][0])
    assert client.post('/api/grants', headers=headers(),
                       json={'recipient_id': PEER, 'record_ids': [RECORD]}).status_code == 200
    return client


def enroll(client, key, rotations=None, wallet=FIXTURE['wallet']):
    body = {'evmAddress': wallet, 'x25519PublicKeyB64': key}
    if rotations is not None:
        body['keyRotations'] = rotations
    return client.post('/api/enroll', headers=headers(), json=body)


def rewrap(client, body=REWRAPPED, user=OWNER):
    return client.post(f'/api/records/{RECORD}/envelopes', headers=headers(user), json=body)


def encryption(client, user):
    return client.get(f'/api/records/{RECORD}/encryption', headers=headers(user))


def test_rotation_moves_existing_file_and_share(setup):
    assert enroll(setup, NEW_KEY, FIXTURE['rotations']).status_code == 200
    # Until the re-wrap runs, both people can still fetch the original envelopes.
    assert encryption(setup, OWNER).json['envelope'] == FIXTURE['before']['envelope']
    assert encryption(setup, PEER).json['envelope'] == FIXTURE['before']['shares'][0]
    assert rewrap(setup).status_code == 200
    for user, envelope in ((OWNER, REWRAPPED['envelope']), (PEER, REWRAPPED['shares'][0])):
        result = encryption(setup, user).json
        assert result['envelope'] == envelope and envelope['sender_public_key'] == NEW_KEY
        assert result['manifest'] == FIXTURE['before']['manifest']
    assert encryption(setup, OUTSIDER).status_code == 403
    assert rewrap(setup).status_code == 200  # Safe to repeat after a lost response.
    listed = setup.get('/api/users', headers=headers(PEER)).json
    owner = next(user for user in listed if user['id'] == OWNER)
    assert owner['x25519PublicKeyB64'] == NEW_KEY and owner['keyRotations'] == FIXTURE['rotations']


def test_retired_key_cannot_be_enrolled_or_used_again(setup):
    assert enroll(setup, NEW_KEY, FIXTURE['rotations']).status_code == 200
    assert enroll(setup, OLD_KEY).status_code == 409
    assert enroll(setup, OLD_KEY, []).status_code == 409
    assert rewrap(setup, {k: FIXTURE['before'][k] for k in ('envelope', 'shares')}).status_code == 400
    stale_share = setup.post(f'/api/records/{RECORD}/encryption', headers=headers(), json={
        'recipient_id': PEER, 'envelope': FIXTURE['before']['shares'][0]})
    assert stale_share.status_code == 409
    assert enroll(setup, NEW_KEY, FIXTURE['rotations']).status_code == 200


def test_key_change_needs_the_wallet_signature(setup):
    assert enroll(setup, NEW_KEY).status_code == 409
    forged = copy.deepcopy(FIXTURE['rotations'])
    forged[0]['signature'] = '0x' + '11' * 65
    assert enroll(setup, NEW_KEY, forged).status_code == 400
    # The signature is bound to the account, so another user cannot replay it.
    replay = setup.post('/api/enroll', headers=headers(OUTSIDER), json={
        'evmAddress': '0x' + '22'*20, 'x25519PublicKeyB64': NEW_KEY, 'keyRotations': FIXTURE['rotations']})
    assert replay.status_code == 400
    assert encryption(setup, OWNER).status_code == 200


@pytest.mark.parametrize('change', [
    {'sequence': 2}, {'sequence': True}, {'previous_public_key': NEW_KEY}, {'next_public_key': 'short'}, {'extra': 1}])
def test_invalid_rotation_history(change):
    with pytest.raises(ValueError):
        validate_rotations([{**FIXTURE['rotations'][0], **change}], OWNER, FIXTURE['wallet'], NEW_KEY)


def test_rewrap_is_owner_only_and_cannot_change_who_has_access(setup):
    url = f'/api/records/{RECORD}/envelopes'
    assert enroll(setup, NEW_KEY, FIXTURE['rotations']).status_code == 200
    for user in (PEER, OUTSIDER):
        assert setup.get(url, headers=headers(user)).status_code == 403
        assert rewrap(setup, user=user).status_code == 403
    assert rewrap(setup, {**REWRAPPED, 'shares': []}).status_code == 409
    assert rewrap(setup, {**REWRAPPED, 'shares': REWRAPPED['shares'] * 2}).status_code == 409
    renamed = {**REWRAPPED['shares'][0], 'recipient_id': OUTSIDER}
    assert rewrap(setup, {**REWRAPPED, 'shares': [renamed]}).status_code == 409
    tampered = {**REWRAPPED['shares'][0], 'recipient_public_key': NEW_KEY}
    assert rewrap(setup, {**REWRAPPED, 'shares': [tampered]}).status_code == 400
    assert encryption(setup, PEER).json['envelope'] == FIXTURE['before']['shares'][0]


def test_vault_is_replaced_only_if_unchanged(setup):
    def put(content, **body):
        target = setup.post('/api/vault/presign-put', headers=headers(), json=body)
        if target.status_code != 200:
            return target
        url = urlparse(target.json['url'])
        return setup.put(url.path + '?' + url.query, data=content)

    def stored():
        url = urlparse(setup.post('/api/vault/presign-get', headers=headers()).json['url'])
        return setup.get(url.path + '?' + url.query).data
    first = hashlib.sha256(b'first').hexdigest()
    assert put(b'first', expected_sha256=None).status_code == 200
    assert put(b'overwrite', expected_sha256=None).status_code == 409
    assert put(b'second', expected_sha256=first).status_code == 200
    assert put(b'other device', expected_sha256=first).status_code == 409
    assert put(b'x', expected_sha256='not a hash').status_code == 400
    assert stored() == b'second'
