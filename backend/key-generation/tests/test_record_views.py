"""Temporary record views: who can open one, when access stops, and what is deleted."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
import uuid
from types import SimpleNamespace

from eth_account import Account
from eth_account.messages import encode_defunct
import pytest

import grant_api
import record_views
from client_document_crypto import message
from local_documents import LocalDocumentStore
from test_vault_rotation import hippius_store

OWNER, PEER, OUTSIDER = (str(uuid.uuid4()) for _ in range(3))
ACCOUNTS = {user: Account.create() for user in (OWNER, PEER, OUTSIDER)}
KEYS = {user: base64.b64encode(os.urandom(32)).decode() for user in ACCOUNTS}


def headers(user=OWNER):
    return {'Authorization': 'Bearer ' + user}


class Setup:
    """The API with a movable clock, over either document store."""
    def __init__(self, app, store):
        self.client, self.store = app.test_client(), store
        self.views = app.extensions['record_views']
        self.time = datetime.now(timezone.utc)
        self.views.now = lambda: self.time

    def stored_files(self):
        if isinstance(self.store, LocalDocumentStore):
            import sqlite3
            with sqlite3.connect(self.store.path) as db:
                return sum(db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('documents', 'envelopes'))
        tables = self.store.catalog.tables
        return len(self.store.s3.objects) + sum(
            len(tables[t]) for t in ('records', 'storage_objects', 'document_key_envelopes'))

    def fail_deletion(self, monkeypatch):
        def fail(*args):
            raise RuntimeError('storage unavailable')
        if isinstance(self.store, LocalDocumentStore):
            monkeypatch.setattr(self.store, 'delete', fail)
        else:
            monkeypatch.setattr(self.store.s3, 'fail_delete', True)

    def create(self, user=OWNER, recipient=PEER, expires=None, identifier=None, **changes):
        body, content = view(user, recipient, identifier)
        body['expires_at'] = expires or (self.time + timedelta(days=7)).isoformat()
        body.update(changes)
        return self.client.post('/api/views', headers=headers(user), data={
            'file': (io.BytesIO(content), 'view'), 'view': json.dumps(body)})

    def open(self, view_id, user=PEER):
        """Status of the three requests that a browser makes to open a file."""
        path = f'/api/records/{view_id}'
        return [self.client.get(path, headers=headers(user)).status_code,
                self.client.get(path + '/encryption', headers=headers(user)).status_code,
                self.client.post(path + '/document', headers=headers(user)).status_code]

    def listed(self, user=OWNER):
        return self.client.get('/api/views', headers=headers(user)).json

    def end(self, view_id, user=OWNER):
        return self.client.post(f'/api/views/{view_id}/end', headers=headers(user), json={})


def view(owner, recipient, identifier=None):
    """A correctly signed upload. The API never decrypts, so random bytes stand in for ciphertext."""
    content = os.urandom(128)
    manifest = {'version': 1, 'record_id': identifier or str(uuid.uuid4()), 'owner_id': owner,
                'owner_wallet': ACCOUNTS[owner].address, 'owner_public_key': KEYS[owner], 'mime': 'text/plain',
                'size': 100, 'ciphertext_sha256': hashlib.sha256(content).hexdigest()}

    def envelope(user):
        value = {'recipient_id': user, 'recipient_public_key': KEYS[user],
                 'wrapped_key': base64.b64encode(os.urandom(60)).decode()}
        signed = ACCOUNTS[owner].sign_message(encode_defunct(text=message(manifest, value)))
        return {**value, 'signature': '0x' + bytes(signed.signature).hex()}
    return {'recipient_id': recipient, 'client_info': {'manifest': manifest, 'envelope': envelope(owner)},
            'envelope': envelope(recipient)}, content


def make_setup(backend, tmp_path, monkeypatch, chain=None):
    monkeypatch.setenv('SUPABASE_URL', 'https://project.example')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'test-public')
    monkeypatch.setenv('SUPABASE_SECRET_KEY', 'test-secret')
    monkeypatch.setenv('DOCUMENT_STORAGE_BACKEND', backend)
    monkeypatch.delenv('FAUCET_ADDRESS', raising=False)
    store = LocalDocumentStore(tmp_path) if backend == 'local' else hippius_store()
    monkeypatch.setattr('local_documents.LocalDocumentStore', lambda *a: store)
    monkeypatch.setattr('hippius_storage.HippiusDocumentStore', lambda *a: store)

    def auth(url, **kwargs):
        user = kwargs['headers']['Authorization'].removeprefix('Bearer ')
        roles = [] if user == PEER else [{'role': 'patient'}]
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: roles if 'user_roles' in url else {'id': user})
    monkeypatch.setattr(grant_api.requests, 'get', auth)
    result = Setup(grant_api.create_app(data_dir=tmp_path, master_key=b'g' * 32, chain=chain), store)
    for user in ACCOUNTS:
        assert result.client.post('/api/enroll', headers=headers(user), json={
            'evmAddress': ACCOUNTS[user].address, 'x25519PublicKeyB64': KEYS[user]}).status_code == 200
    return result


@pytest.fixture(params=['local', 'hippius'])
def setup(request, tmp_path, monkeypatch):
    return make_setup(request.param, tmp_path, monkeypatch)


def test_only_the_chosen_recipient_can_open_a_view(setup):
    created = setup.create()
    assert created.status_code == 201 and created.json['status'] == 'active'
    view_id = created.json['id']
    assert setup.open(view_id) == [200] * 3
    assert setup.open(view_id, OUTSIDER) == [403] * 3
    assert [item['id'] for item in setup.listed()] == [view_id]
    assert [item['id'] for item in setup.listed(PEER)] == [view_id]
    assert setup.listed(OUTSIDER) == []


def test_access_stops_at_the_end_date_before_any_cleanup(setup):
    view_id = setup.create().json['id']
    setup.time += timedelta(days=7) - timedelta(seconds=2)
    assert setup.open(view_id) == [200] * 3
    setup.time += timedelta(seconds=2)
    assert setup.open(view_id) == [403] * 3
    assert setup.listed()[0]['status'] == 'expired' and setup.listed()[0]['deleted_at'] is None
    setup.views.sweep()
    assert setup.stored_files() == 0
    # The history stays, without the file.
    item = setup.listed()[0]
    assert item['status'] == 'expired' and item['deleted_at'] and item['ended_at'] == item['expires_at']
    assert setup.open(view_id) == [404] * 3


def test_ending_a_view_deletes_it_and_leaves_others_alone(setup):
    kept, ended = setup.create().json['id'], setup.create().json['id']
    before = setup.stored_files()
    assert setup.end(ended, PEER).status_code == 404
    assert setup.end(ended, OUTSIDER).status_code == 404
    result = setup.end(ended).json
    assert result['status'] == 'revoked' and result['deleted_at']
    assert setup.stored_files() == before / 2
    assert setup.open(ended) == [404] * 3 and setup.open(kept) == [200] * 3
    assert setup.end(ended).json == result  # Safe to repeat.
    setup.views.sweep()
    assert setup.open(kept) == [200] * 3


def test_failed_deletion_blocks_access_and_is_retried(setup, monkeypatch):
    view_id = setup.create().json['id']
    with monkeypatch.context() as patch:
        setup.fail_deletion(patch)
        result = setup.end(view_id).json
        assert result['status'] == 'revoked' and result['deleted_at'] is None
        assert setup.open(view_id) == [403] * 3
        setup.views.sweep()
        assert setup.stored_files() > 0
    setup.views.sweep()
    assert setup.stored_files() == 0 and setup.listed()[0]['deleted_at']


def test_failed_creation_leaves_nothing_behind(setup, monkeypatch):
    def fail(*args):
        raise RuntimeError('storage unavailable')
    monkeypatch.setattr(setup.store, 'save_envelope', fail)
    assert setup.create().status_code == 503
    assert setup.stored_files() == 0 and setup.listed() == []


def test_abandoned_creation_is_removed_later(setup, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(setup.views, 'end', lambda *a: None)
        patch.setattr(setup.views.rows, 'update', lambda *a, **k: None)
        assert setup.create().status_code == 503
    assert setup.stored_files() > 0 and setup.listed() == []
    setup.views.sweep()
    assert setup.stored_files() > 0  # It could still be uploading.
    setup.time += timedelta(hours=1)
    setup.views.sweep()
    assert setup.stored_files() == 0


def test_a_view_cannot_be_reshared_or_mixed_with_vault_records(setup):
    view_id = setup.create().json['id']
    assert setup.client.get('/api/records', headers=headers()).json == []
    assert setup.client.post('/api/grants', headers=headers(), json={
        'recipient_id': OUTSIDER, 'record_ids': [view_id]}).status_code == 403
    assert setup.client.post(f'/api/records/{view_id}/encryption', headers=headers(), json={
        'recipient_id': OUTSIDER, 'envelope': {}}).status_code == 409
    body, content = view(OWNER, PEER)
    upload = setup.client.post('/api/records', headers=headers(), data={
        'file': (io.BytesIO(content), 'a.txt'), 'kind': 'Record view', 'client_info': json.dumps(body['client_info'])})
    assert upload.status_code == 400


def test_a_view_keeps_working_after_the_owner_moves_its_keys(setup):
    """Vault key replacement lists and re-saves the wrapped keys of active views too."""
    view_id = setup.create().json['id']
    path = f'/api/records/{view_id}/envelopes'
    saved = setup.client.get(path, headers=headers()).json
    assert len(saved['shares']) == 1
    assert setup.client.post(path, headers=headers(), json={
        'envelope': saved['envelope'], 'shares': saved['shares']}).status_code == 200
    assert setup.open(view_id) == [200] * 3


def test_invalid_views_are_rejected(setup):
    now = setup.time
    for expires in ('soon', now.replace(tzinfo=None).isoformat(), (now - timedelta(days=1)).isoformat(),
                    (now + timedelta(minutes=1)).isoformat(), (now + timedelta(days=400)).isoformat()):
        assert setup.create(expires=expires).status_code == 400
    assert setup.create(recipient=OWNER).status_code == 400
    assert setup.create(user=PEER, recipient=OWNER).status_code == 403  # Not a patient.
    other, _ = view(OWNER, OUTSIDER)
    assert setup.create(envelope=other['envelope']).status_code == 400
    assert setup.create(extra=1).status_code == 400
    identifier = str(uuid.uuid4())
    assert setup.create(identifier=identifier).status_code == 201
    assert setup.create(identifier=identifier).status_code == 409
    assert len(setup.listed()) == 1


def test_blockchain_grant_is_needed_as_well(tmp_path, monkeypatch):
    chain = SimpleNamespace(identity='test', registry_address='0x' + '33' * 20, granted=False)
    chain.wallet_resource = lambda *args: chain.granted
    chain.wallet_shares = lambda *args: []
    setup = make_setup('local', tmp_path, monkeypatch, chain)
    view_id = setup.create().json['id']
    assert setup.open(view_id) == [403] * 3
    chain.granted = True
    assert setup.open(view_id) == [200] * 3
    setup.time += timedelta(days=8)  # The contract has no end date, so the API must enforce it.
    assert setup.open(view_id) == [403] * 3


def test_times_from_the_database_are_understood():
    row = {'expires_at': '2026-12-30T04:11:55.123456+00:00'}
    views = record_views.RecordViews(SimpleNamespace(view_rows=None))
    views.now = lambda: datetime(2026, 12, 30, 4, 11, 55, tzinfo=timezone.utc)
    assert not views.expired(row)
    views.now = lambda: datetime(2026, 12, 30, 4, 11, 56, tzinfo=timezone.utc)
    assert views.expired(row)
