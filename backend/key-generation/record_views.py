"""Temporary, read-only copies of chosen records for one recipient.

The patient's vault holds the only permanent copy. A view is a separate browser-encrypted
file with its own key and an end date. The API cannot read it. Once a view ends, no request
can open it, and its file and wrapped keys are deleted from storage.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import logging
import sqlite3
from threading import Event, Thread

VIEW_KIND = 'Record view'
VIEW_NAME = 'record-view.txt'  # The server can read file names, so this one says nothing.
MIN_LIFETIME = timedelta(minutes=5)
MAX_LIFETIME = timedelta(days=366)
ABANDONED_AFTER = timedelta(hours=1)
SWEEP_SECONDS = 60
OPEN_STATES = ('creating', 'active')
COLUMNS = ('id', 'owner_id', 'recipient_id', 'recipient_name', 'state', 'created_at',
           'expires_at', 'ended_at', 'ended_reason', 'deleted_at')
logger = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc)


def timestamp(value):
    """One UTC text form, so stored times also sort correctly as text."""
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def parse_expiry(value, now):
    """Accept an end date with an explicit time zone, within the allowed range."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Invalid end date')
    expires = datetime.fromisoformat(value)
    if expires.tzinfo is None or not now + MIN_LIFETIME <= expires <= now + MAX_LIFETIME:
        raise ValueError('Invalid end date')
    return expires


class SupabaseViewRows:
    def __init__(self, catalog):
        self.catalog = catalog

    def _table(self, method='GET', params=None, **kwargs):
        if method != 'GET':
            kwargs['headers'] = {'Prefer': 'return=representation'}
        return self.catalog.table('record_views', method, params=params or {}, **kwargs)

    def insert(self, row):
        self._table('POST', json=row)

    def get(self, identifier):
        rows = self._table(params={'id': 'eq.' + identifier, 'select': '*'})
        return rows[0] if rows else None

    def select(self, **equals):
        params = {name: 'eq.' + value for name, value in equals.items()}
        rows = []
        while True:  # Page explicitly rather than drop rows at the REST limit.
            page = self._table(params={**params, 'select': '*', 'order': 'created_at.desc,id',
                                       'limit': 500, 'offset': len(rows)})
            rows.extend(page)
            if not page:
                return rows

    def update(self, identifier, states, **fields):
        for state in states:
            rows = self._table('PATCH', {'id': 'eq.' + identifier, 'state': 'eq.' + state}, json=fields)
            if rows:
                return rows[0]
        return None


class LocalViewRows:
    def __init__(self, path):
        self.path = path
        with closing(self._db()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS record_views (
                id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, recipient_id TEXT NOT NULL,
                recipient_name TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, ended_at TEXT, ended_reason TEXT, deleted_at TEXT)""")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def insert(self, row):
        with closing(self._db()) as db, db:
            db.execute(f"INSERT INTO record_views VALUES ({','.join('?' * len(COLUMNS))})",
                       [row.get(name) for name in COLUMNS])

    def get(self, identifier):
        rows = self.select(id=identifier)
        return rows[0] if rows else None

    # Column names below are internal constants, never request input.
    def select(self, **equals):
        where = ' AND '.join(name + '=?' for name in equals)
        with closing(self._db()) as db:
            rows = db.execute(f'SELECT * FROM record_views WHERE {where} ORDER BY created_at DESC, id',
                              list(equals.values())).fetchall()
        return [dict(row) for row in rows]

    def update(self, identifier, states, **fields):
        with closing(self._db()) as db, db:
            changed = db.execute(
                f"UPDATE record_views SET {','.join(name + '=?' for name in fields)} "
                f"WHERE id=? AND state IN ({','.join('?' * len(states))})",
                [*fields.values(), identifier, *states]).rowcount
        return self.get(identifier) if changed else None


class RecordViews:
    def __init__(self, documents, now=utc_now):
        self.documents, self.rows, self.now = documents, documents.view_rows, now

    def create(self, *, owner, recipient, recipient_name, expires, content, client_info, envelope):
        """Store one view. If any step fails, nothing stays readable and the parts are removed."""
        identifier = client_info['manifest']['record_id']
        self.rows.insert({'id': identifier, 'owner_id': owner, 'recipient_id': recipient,
                          'recipient_name': recipient_name, 'state': 'creating',
                          'created_at': timestamp(self.now()), 'expires_at': timestamp(expires)})
        try:
            self.documents.add(owner, VIEW_NAME, [], client_info['manifest']['mime'], content,
                               identifier=identifier, kind=VIEW_KIND, client_info=client_info)
            self.documents.save_envelope(identifier, owner, recipient, envelope)
            row = self.rows.update(identifier, ('creating',), state='active')
            if row is None:
                raise RuntimeError('View ended while it was being created')
            return row
        except Exception:
            try:
                self.end(identifier, 'failed')
            except Exception as error:  # The sweeper removes abandoned views later.
                logger.warning('Could not clean up a failed view: %s', type(error).__name__)
            raise

    def expired(self, row):
        return datetime.fromisoformat(row['expires_at']) <= self.now()

    def allows(self, identifier, recipient):
        """The end date is checked on every request, so access never waits for the sweeper."""
        row = self.rows.get(identifier)
        return bool(row and row['state'] == 'active' and row['recipient_id'] == recipient
                    and not self.expired(row))

    def for_user(self, user):
        """Views this user made or received, without ones that were never finished."""
        rows = self.rows.select(owner_id=user) + self.rows.select(recipient_id=user)
        return [self.describe(row) for row in rows
                if row['state'] != 'creating' and row['ended_reason'] != 'failed']

    def describe(self, row):
        ended = row['ended_reason'] or ('expired' if self.expired(row) else None)
        return {**{name: row[name] for name in ('id', 'owner_id', 'recipient_id', 'recipient_name',
                                                'created_at', 'expires_at', 'deleted_at')},
                'status': ended or 'active',
                'ended_at': row['ended_at'] or (row['expires_at'] if ended else None)}

    def end(self, identifier, reason):
        """Block access first, then delete. A failed deletion is retried by the sweeper."""
        row = self.rows.get(identifier)
        if row and row['state'] in OPEN_STATES:
            if self.expired(row):
                reason = 'expired'
            ended = row['expires_at'] if reason == 'expired' else timestamp(self.now())
            self.rows.update(identifier, OPEN_STATES, state='ending', ended_at=ended, ended_reason=reason)
        return self._delete(self.rows.get(identifier))

    def _delete(self, row):
        if row is None or row['state'] != 'ending':
            return row
        try:
            self.documents.delete(row['id'], row['owner_id'])
        except Exception as error:
            logger.warning('View deletion will be retried: %s', type(error).__name__)
            return row
        return self.rows.update(row['id'], ('ending',), state='ended', deleted_at=timestamp(self.now())) or row

    def sweep(self):
        """End views past their date, drop abandoned uploads and retry unfinished deletions."""
        for row in self.rows.select(state='active'):
            if self.expired(row):
                self.end(row['id'], 'expired')
        for row in self.rows.select(state='creating'):
            if self.now() - datetime.fromisoformat(row['created_at']) >= ABANDONED_AFTER:
                self.end(row['id'], 'failed')
        for row in self.rows.select(state='ending'):
            self._delete(row)

    def start_sweeper(self):
        """Run from the long-lived server entry points only, not from every created app."""
        def run():
            while True:
                try:
                    self.sweep()
                except Exception as error:
                    logger.warning('View clean-up will be retried: %s', type(error).__name__)
                Event().wait(SWEEP_SECONDS)
        Thread(target=run, name='record-view-sweeper', daemon=True).start()
