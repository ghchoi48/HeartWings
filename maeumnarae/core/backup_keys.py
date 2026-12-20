"""Backup-only v1 credential envelopes; never accept a live slot document."""

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from maeumnarae.core import key_manager as km
from maeumnarae.core.database import BACKUP_SCHEMA_VERSIONS, SCHEMA_VERSION
from maeumnarae.core.program_info import PROGRAM_VERSION

CONTEXT = {'purpose', 'container_version', 'encryption_version', 'schema_version',
           'payload_version', 'kind', 'backup_id', 'source_id', 'created_at', 'app_version'}
KINDS = {'full', 'personal', 'counseling_school'}


MANAGED = ('automatic', 'before-restore', 'before-partial-restore', 'before-reset')


class BackupRoot:
    """Transient credential for local verification. Never serialize it."""

    def __init__(self, data, dek, binding):
        self.key = km.backup_root(data, dek, binding)
        self.source_id = binding[0]


def context(kind, source_id, reason=None, *, when=None):
    value = dict(purpose='backup', container_version=1, encryption_version=1,
                 schema_version=SCHEMA_VERSION, payload_version=1 if kind == 'full' else 3,
                 kind=kind, backup_id=str(uuid4()), source_id=source_id,
                 created_at=(when or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='seconds'),
                 app_version=PROGRAM_VERSION)
    if reason is not None:
        value['reason'] = reason
    check_context(value)
    return value


def check_context(value):
    managed = isinstance(value, dict) and 'reason' in value
    km._fields(value, CONTEXT | {'reason'} if managed else CONTEXT)
    if managed and (value['reason'] not in MANAGED or value['kind'] != 'full'):
        raise km.KeyFormatError()
    if (value['purpose'] != 'backup' or type(value['kind']) is not str or value['kind'] not in KINDS or
            type(value['schema_version']) is not int or value['schema_version'] not in BACKUP_SCHEMA_VERSIONS or
            any(type(value[k]) is not int or value[k] != expected for k, expected in
                [('container_version', 1), ('encryption_version', 1),
                 ('payload_version', 1 if value['kind'] == 'full' else 3)])):
        raise km.KeyFormatError()
    km._uuid(value['backup_id'])
    km._uuid(value['source_id'])
    if (type(value['app_version']) is not str or not 1 <= len(value['app_version']) <= 64 or
            not value['app_version'].isascii() or type(value['created_at']) is not str or len(value['created_at']) != 25):
        raise km.KeyFormatError()
    try:
        at = datetime.fromisoformat(value['created_at'])
        if at.utcoffset() != timezone.utc.utcoffset(at) or at.isoformat(timespec='seconds') != value['created_at']:
            raise ValueError()
    except ValueError:
        raise km.KeyFormatError() from None


def mac(value, dek, ctx, label):
    key = km._derive(dek, km._uuid(ctx['backup_id']).bytes, label)
    return km._encode(hmac.digest(key, km._json(value), 'sha256'))


def _kek(kind, secret, salt, ctx):
    if kind == 'backup-root':
        if isinstance(secret, BackupRoot):
            if secret.source_id != ctx['source_id']:
                raise km.AuthenticationError()
            root = secret.key
        else:
            root = km._derive(km._recovery_bytes(secret), km._uuid(ctx['source_id']).bytes,
                              b'hw/backup/root/v1')
        return km._derive(root, salt, b'hw/backup/wrap/v1')
    if kind == 'legacy-backup':
        root = km._kek('password', km._password_bytes(secret), salt)
        return km._derive(root, km._uuid(ctx['backup_id']).bytes, b'hw/backup/wrap/v1')
    if kind == 'password':
        return km._kek(kind, km._password_bytes(secret), salt)
    return km._derive(km._recovery_bytes(secret), salt, b'hw/backup/recovery/v1')


def _aad(ctx, slot):
    return km._json(dict(context=ctx, aead='aes-256-gcm',
                         slot={k: v for k, v in slot.items() if k != 'wrapped_dek'}))


def create(ctx, password, recovery_key=None):
    check_context(ctx)
    if 'reason' in ctx:
        if recovery_key is not None:
            raise km.KeyFormatError()
        credentials = [('backup-root' if isinstance(password, BackupRoot) else 'legacy-backup', password)]
    else:
        km._password_bytes(password, new=True)
        credentials = [('password', password)]
        if recovery_key is not None:
            credentials.append(('recovery', recovery_key))
    dek = secrets.token_bytes(32)
    slots = []
    for kind, secret in credentials:
        password_based = kind in ('password', 'legacy-backup')
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        slot = dict(slot_id=str(uuid4()), type=kind, salt=km._encode(salt), nonce=km._encode(nonce),
                    kdf='argon2id' if password_based else 'hkdf-sha256',
                    params=dict(km._PASSWORD_PARAMS) if password_based else {})
        slot['wrapped_dek'] = km._encode(AESGCM(_kek(kind, secret, salt, ctx)).encrypt(nonce, dek, _aad(ctx, slot)))
        slots.append(slot)
    doc = dict(context=ctx, slots=slots)
    doc['mac'] = mac(doc, dek, ctx, b'hw/backup/keyslots/v1')
    return km._json(doc), dek


def parse(data):
    doc = km._object(data)
    km._fields(doc, {'context', 'slots', 'mac'})
    check_context(doc['context'])
    slots = doc['slots']
    if type(slots) is not list or not 1 <= len(slots) <= 2:
        raise km.KeyFormatError()
    if 'reason' in doc['context']:
        if len(slots) != 1 or not isinstance(slots[0], dict):
            raise km.KeyFormatError()
        slot = slots[0]
        if slot.get('type') not in ('backup-root', 'legacy-backup'):
            raise km.KeyFormatError()
        km._check_slot({**slot, 'type': 'recovery' if slot['type'] == 'backup-root' else 'password'})
        km._binary(doc['mac'], 32)
        return doc
    for slot in slots:
        km._check_slot(slot)
    if ([s['type'] for s in slots] != ['password', 'recovery'][:len(slots)] or
            len({s['slot_id'] for s in slots}) != len(slots)):
        raise km.KeyFormatError()
    km._binary(doc['mac'], 32)
    return doc


def unlock(data, credential, *, recovery=False):
    doc = parse(data)  # Validate every slot and its KDF costs before deriving anything.
    kind = 'recovery' if recovery else 'password'
    if 'reason' in doc['context']:
        kind = 'backup-root' if recovery or isinstance(credential, BackupRoot) else 'legacy-backup'
    slot = next((s for s in doc['slots'] if s['type'] == kind), None)
    if slot is None:
        raise km.AuthenticationError()
    try:
        dek = AESGCM(_kek(kind, credential, km._binary(slot['salt'], 16), doc['context'])).decrypt(
            km._binary(slot['nonce'], 12), km._binary(slot['wrapped_dek'], 48), _aad(doc['context'], slot))
    except InvalidTag:
        raise km.AuthenticationError() from None
    unsigned = {k: v for k, v in doc.items() if k != 'mac'}
    if not hmac.compare_digest(doc['mac'], mac(unsigned, dek, doc['context'], b'hw/backup/keyslots/v1')):
        raise km.AuthenticationError()
    return doc['context'], dek


def internal_metadata(ctx, slots):
    return km._json(dict(context=ctx, keyslots_sha256=hashlib.sha256(slots).hexdigest())).decode('ascii')
