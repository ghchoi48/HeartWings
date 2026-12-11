"""운영 DB의 독립적인 v1 키 슬롯. 공개 문서 표현은 불변인 정규 JSON bytes다."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


MAX_FILE_BYTES = 64 * 1024
MAX_COUNTER = 2**63 - 1
_PASSWORD_PARAMS = {"version": 19, "memory_kib": 65536, "iterations": 3, "lanes": 1}
_KDF_LOCK = Lock()
_HEADER = {"format_version", "purpose", "db_id", "key_generation"}
_SLOT = {"slot_id", "type", "kdf", "params", "salt", "nonce", "wrapped_dek"}
_LIVE = _HEADER | {"slot_revision", "slots", "backup_context", "mac"}


class KeyManagerError(ValueError):
    """민감한 입력을 포함하지 않는 오류."""


class KeyFormatError(KeyManagerError):
    def __init__(self):
        super().__init__("보안 설정 파일에 문제가 있습니다.")


class AuthenticationError(KeyManagerError):
    def __init__(self):
        super().__init__("비밀번호 또는 복구 키가 올바르지 않습니다.")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _object(data):
    if type(data) is not bytes or not 0 < len(data) <= MAX_FILE_BYTES:
        raise KeyFormatError()
    # All v1 field names and values use plain ASCII identifiers or base encodings.
    # No valid token needs an escape. Bound nesting before invoking the JSON decoder.
    if b"\\" in data:
        raise KeyFormatError()
    depth = 0
    for structural in data.split(b'"')[::2]:
        for byte in structural:
            if byte in b"[{":
                depth += 1
                if depth > 8:
                    raise KeyFormatError()
            elif byte in b"]}":
                depth -= 1
                if depth < 0:
                    raise KeyFormatError()
    try:
        value = json.loads(data.decode("ascii"))
        # Writer canonical form also excludes duplicate keys, BOM and alternate encodings.
        if type(value) is not dict or _json(value) != data:
            raise KeyFormatError()
    except (ValueError, RecursionError):
        raise KeyFormatError() from None
    return value


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _binary(value, size):
    if type(value) is not str or len(value) != (size * 8 + 5) // 6:
        raise KeyFormatError()
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise KeyFormatError() from None
    if len(raw) != size or _encode(raw) != value:
        raise KeyFormatError()
    return raw


def _uuid(value):
    if type(value) is not str or len(value) != 36:
        raise KeyFormatError()
    try:
        uid = UUID(value)
    except ValueError:
        raise KeyFormatError() from None
    if uid.version != 4 or str(uid) != value:
        raise KeyFormatError()
    return uid


def _counter(value):
    if type(value) is not int or not 1 <= value <= MAX_COUNTER:
        raise KeyFormatError()


def _fields(obj, fields):
    if type(obj) is not dict or obj.keys() != fields:
        raise KeyFormatError()


def _header(doc):
    return {key: doc[key] for key in _HEADER}


def _check_header(doc, db_id, generation):
    if type(doc["format_version"]) is not int or doc["format_version"] != 1 or doc["purpose"] != "live":
        raise KeyFormatError()
    _uuid(doc["db_id"])
    _counter(doc["key_generation"])
    _counter(generation)
    if doc["db_id"] != db_id or doc["key_generation"] != generation:
        raise KeyFormatError()


def _check_slot(slot):
    _fields(slot, _SLOT)
    _uuid(slot["slot_id"])
    if slot["type"] == "password":
        if slot["kdf"] != "argon2id" or _json(slot["params"]) != _json(_PASSWORD_PARAMS):
            raise KeyFormatError()
    elif slot["type"] == "recovery":
        if slot["kdf"] != "hkdf-sha256" or slot["params"] != {}:
            raise KeyFormatError()
    else:
        raise KeyFormatError()
    _binary(slot["salt"], 16)
    _binary(slot["nonce"], 12)
    _binary(slot["wrapped_dek"], 48)


def _parse(data, db_id, generation):
    doc = _object(data)
    _fields(doc, _LIVE)
    _check_header(doc, db_id, generation)
    _counter(doc["slot_revision"])
    slots = doc["slots"]
    if type(slots) is not list or not 1 <= len(slots) <= 2:
        raise KeyFormatError()
    for slot in slots:
        _check_slot(slot)
    if [s["type"] for s in slots] != ["password", "recovery"][:len(slots)]:
        raise KeyFormatError()
    if len({s["slot_id"] for s in slots}) != len(slots):
        raise KeyFormatError()
    context = doc["backup_context"]
    if len(slots) == 2:
        _fields(context, {"salt", "nonce", "wrapped_root"})
        _binary(context["salt"], 16)
        _binary(context["nonce"], 12)
        _binary(context["wrapped_root"], 48)
    elif context is not None:
        raise KeyFormatError()
    _binary(doc["mac"], 32)
    return doc


def _derive(secret, salt, label):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=label).derive(secret)


def generate_recovery_key():
    raw = secrets.token_bytes(32)
    checksum = hashlib.sha256(raw).digest()[:3]
    code = base64.b32encode(raw + checksum).decode("ascii")
    return "-".join(code[start:start + 4] for start in range(0, len(code), 4))


def _recovery_bytes(code):
    if type(code) is not str or len(code) > 128 or not code.isascii():
        raise AuthenticationError()
    compact = code.replace("-", "").replace(" ", "").upper()
    if len(compact) != 56:
        raise AuthenticationError()
    try:
        raw = base64.b32decode(compact)
    except binascii.Error:
        raise AuthenticationError() from None
    if len(raw) != 35 or not hmac.compare_digest(raw[32:], hashlib.sha256(raw[:32]).digest()[:3]):
        raise AuthenticationError()
    return raw[:32]


def _password_bytes(value, *, new=False):
    if type(value) is not str or not value or "\x00" in value:
        raise AuthenticationError()
    if new and len(value) < 12:
        raise KeyManagerError("새 비밀번호를 12자 이상 입력해 주세요.")
    try:
        return value.encode("utf-8")
    except UnicodeError:
        raise AuthenticationError() from None


def _kek(kind, secret, salt):
    if kind == "recovery":
        return _derive(secret, salt, b"hw/live/recovery/v1")
    with _KDF_LOCK:
        try:
            return Argon2id(salt=salt, length=32, memory_cost=_PASSWORD_PARAMS["memory_kib"],
                            iterations=_PASSWORD_PARAMS["iterations"], lanes=_PASSWORD_PARAMS["lanes"]).derive(secret)
        except (MemoryError, UnsupportedAlgorithm):
            raise KeyManagerError("비밀번호를 확인할 실행 환경을 준비하지 못했습니다.") from None


def _aad(doc, slot):
    fields = {key: value for key, value in slot.items() if key != "wrapped_dek"}
    return _json({**_header(doc), **fields, "aead": "aes-256-gcm"})


def _wrap(doc, kind, secret, dek):
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    slot = {"slot_id": str(uuid4()), "type": kind, "salt": _encode(salt), "nonce": _encode(nonce),
            "kdf": "argon2id" if kind == "password" else "hkdf-sha256",
            "params": _PASSWORD_PARAMS if kind == "password" else {}}
    cipher = AESGCM(_kek(kind, secret, salt))
    slot["wrapped_dek"] = _encode(cipher.encrypt(nonce, dek, _aad(doc, slot)))
    return slot


def _unwrap(doc, slot, secret):
    cipher = AESGCM(_kek(slot["type"], secret, _binary(slot["salt"], 16)))
    try:
        return cipher.decrypt(_binary(slot["nonce"], 12), _binary(slot["wrapped_dek"], 48), _aad(doc, slot))
    except InvalidTag:
        raise AuthenticationError() from None


def _backup_context(doc, dek, raw):
    root = _derive(raw, _uuid(doc["db_id"]).bytes, b"hw/backup/root/v1")
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    key = _derive(dek, salt, b"hw/live/backup-context/v1")
    aad = _json({**_header(doc), "use": "backup-context"})
    return {"salt": _encode(salt), "nonce": _encode(nonce),
            "wrapped_root": _encode(AESGCM(key).encrypt(nonce, root, aad))}


def backup_root(data, dek, binding):
    if not binding or hashlib.sha256(data).digest() != binding[-1]:
        raise AuthenticationError()
    doc = _parse(data, *binding[:2])
    _authenticate(doc, dek)
    context = doc["backup_context"]
    if not context:
        raise AuthenticationError()
    key = _derive(dek, _binary(context["salt"], 16), b"hw/live/backup-context/v1")
    aad = _json({**_header(doc), "use": "backup-context"})
    try:
        return AESGCM(key).decrypt(_binary(context["nonce"], 12),
                                   _binary(context["wrapped_root"], 48), aad)
    except InvalidTag:
        raise AuthenticationError() from None


def _mac(doc, dek):
    if type(dek) is not bytes or len(dek) != 32:
        raise AuthenticationError()
    key = _derive(dek, _uuid(doc["db_id"]).bytes, b"hw/live/metadata/v1")
    body = {k: v for k, v in doc.items() if k != "mac"}
    return hmac.digest(key, _json(body), "sha256")


def _authenticate(doc, dek):
    if not hmac.compare_digest(_mac(doc, dek), _binary(doc["mac"], 32)):
        raise AuthenticationError()


def _seal(doc, dek):
    _counter(doc["slot_revision"])
    doc["mac"] = _encode(_mac(doc, dek))
    return _json(doc)


def create_key_file(password, *, recovery_key=None, db_id=None, generation=1, existing_password=False):
    """Return (public document bytes, DEK). Only migration may pass existing_password=True."""
    identity = str(uuid4()) if db_id is None else db_id
    doc = {"format_version": 1, "purpose": "live", "db_id": identity, "key_generation": generation,
           "slot_revision": 1, "backup_context": None}
    _check_header(doc, identity, generation)
    dek = secrets.token_bytes(32)
    doc["slots"] = [_wrap(doc, "password", _password_bytes(password, new=not existing_password), dek)]
    if recovery_key is not None:
        raw = _recovery_bytes(recovery_key)
        doc["slots"].append(_wrap(doc, "recovery", raw, dek))
        doc["backup_context"] = _backup_context(doc, dek, raw)
    return _seal(doc, dek), dek


@dataclass(frozen=True)
class KeyFileInfo:
    db_id: str
    generation: int
    revision: int
    recovery_slot_id: str | None
    digest: bytes


def inspect_key_file(data):
    """Structurally valid routing hints. Compare all fields to the authenticated DB row after unlock."""
    header = _object(data)
    doc = _parse(data, header.get("db_id"), header.get("key_generation"))
    recovery = doc["slots"][1]["slot_id"] if len(doc["slots"]) == 2 else None
    return KeyFileInfo(doc["db_id"], doc["key_generation"], doc["slot_revision"], recovery,
                       hashlib.sha256(data).digest())


def _slot(doc, kind):
    for slot in doc["slots"]:
        if slot["type"] == kind:
            return slot
    raise AuthenticationError()


def unlock_password(data, password, *, db_id, generation):
    doc = _parse(data, db_id, generation)
    dek = _unwrap(doc, _slot(doc, "password"), _password_bytes(password))
    _authenticate(doc, dek)
    return dek


def verify_key_file(data, dek, *, db_id, generation):
    _authenticate(_parse(data, db_id, generation), dek)


def unlock_recovery(data, code, *, db_id, generation):
    doc = _parse(data, db_id, generation)
    dek = _unwrap(doc, _slot(doc, "recovery"), _recovery_bytes(code))
    _authenticate(doc, dek)
    return dek


def change_slot(data, dek, kind, credential, *, db_id, generation):
    """Replace password, or add/replace recovery. Input bytes remain unchanged."""
    doc = _parse(data, db_id, generation)
    _authenticate(doc, dek)
    if kind == "password":
        doc["slots"][0] = _wrap(doc, kind, _password_bytes(credential, new=True), dek)
    elif kind == "recovery":
        raw = _recovery_bytes(credential)
        doc["slots"][1:] = [_wrap(doc, kind, raw, dek)]
        doc["backup_context"] = _backup_context(doc, dek, raw)
    else:
        raise KeyFormatError()
    doc["slot_revision"] += 1
    return _seal(doc, dek)


def delete_slot(data, dek, kind, *, db_id, generation):
    doc = _parse(data, db_id, generation)
    _authenticate(doc, dek)
    if kind == "password":
        raise KeyManagerError("비밀번호 잠금 해제 방법을 유지해야 합니다.")
    if kind != "recovery" or len(doc["slots"]) != 2:
        raise KeyFormatError()
    doc["slots"].pop()
    doc["backup_context"] = None
    doc["slot_revision"] += 1
    return _seal(doc, dek)


def export_recovery_file(data, dek, *, db_id, generation):
    doc = _parse(data, db_id, generation)
    _authenticate(doc, dek)
    return _json({**_header(doc), "slot": _slot(doc, "recovery")})


def open_recovery_file(data, code, *, db_id, generation, slot_id):
    """Caller checks these bindings against the decrypted DB before permitting writes."""
    doc = _object(data)
    _fields(doc, _HEADER | {"slot"})
    _check_header(doc, db_id, generation)
    slot = doc["slot"]
    _check_slot(slot)
    if slot["type"] != "recovery" or slot["slot_id"] != slot_id:
        raise KeyFormatError()
    return _unwrap(doc, slot, _recovery_bytes(code))


def recovery_identity(data):
    """Unauthenticated hints for locating the encrypted binding after unwrapping."""
    doc = _object(data)
    _fields(doc, _HEADER | {"slot"})
    _check_header(doc, doc["db_id"], doc["key_generation"])
    _check_slot(doc["slot"])
    if doc["slot"]["type"] != "recovery":
        raise KeyFormatError()
    return doc["db_id"], doc["key_generation"], doc["slot"]["slot_id"]


def rebuild_from_recovery(data, code, password, *, db_id, generation, slot_id, revision):
    dek = open_recovery_file(data, code, db_id=db_id, generation=generation, slot_id=slot_id)
    saved = _object(data)
    doc = {**_header(saved), "slot_revision": revision + 1}
    doc["slots"] = [_wrap(doc, "password", _password_bytes(password, new=True), dek), saved["slot"]]
    doc["backup_context"] = _backup_context(doc, dek, _recovery_bytes(code))
    return _seal(doc, dek)


def read_key_file(path: Path):
    """Bounded untrusted bytes. Structural and cryptographic checks occur at unlock."""
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise KeyManagerError("보안 설정 파일을 읽지 못했습니다.") from None
    if not 0 < len(data) <= MAX_FILE_BYTES:
        raise KeyFormatError()
    return data


def save_key_file(path: Path, data, dek, *, db_id, generation, replace_existing=False):
    """Publish one authenticated file. Caller owns the DB lock and multi-file journal."""
    _authenticate(_parse(data, db_id, generation), dek)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".keyslots-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(temporary, path)
            temporary = None
        else:
            # Publish the complete inode without clobbering a competing creation.
            os.link(temporary, path)
    except OSError:
        raise KeyManagerError("보안 설정 파일을 저장하지 못했습니다.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
