import base64
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from maeumnarae.core import key_manager as km


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def flip(value):
    return ("A" if value[0] != "A" else "B") + value[1:]


class KeyManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = "길고 안전한 합성 '비밀번호'"
        cls.code = km.generate_recovery_key()
        cls.target = {"db_id": str(uuid4()), "generation": 7}
        cls.data, cls.dek = km.create_key_file(cls.password, recovery_key=cls.code, **cls.target)

    def test_unlock_both_and_inspect(self):
        info = km.inspect_key_file(self.data)
        self.assertEqual((info.db_id, info.generation, info.revision),
                         (self.target["db_id"], 7, 1))
        self.assertEqual(info.digest, hashlib.sha256(self.data).digest())
        self.assertEqual(km.unlock_password(self.data, self.password, **self.target), self.dek)
        self.assertEqual(km.unlock_recovery(self.data, self.code.lower().replace("-", " "), **self.target), self.dek)
        self.assertEqual(len(self.dek), 32)

    def test_wrong_credentials(self):
        for fn, secret in [(km.unlock_password, self.password + "!"),
                           (km.unlock_recovery, km.generate_recovery_key()),
                           (km.unlock_recovery, flip(self.code)),
                           (km.unlock_recovery, "=" * 56)]:
            with self.subTest(fn=fn.__name__), self.assertRaises(km.AuthenticationError) as exc:
                fn(self.data, secret, **self.target)
            self.assertNotIn(secret, str(exc.exception))

    def test_independent_secrets_and_public_files(self):
        other, other_dek = km.create_key_file(self.password, recovery_key=self.code)
        self.assertNotEqual(other_dek, self.dek)
        doc, second = json.loads(self.data), json.loads(other)
        for field in ("slot_id", "salt", "nonce", "wrapped_dek"):
            self.assertEqual(len({s[field] for d in (doc, second) for s in d["slots"]}), 4)
        for secret in (self.dek, self.password.encode(), self.code.encode(),
                       base64.urlsafe_b64encode(self.dek).rstrip(b"="), self.dek.hex().encode()):
            self.assertNotIn(secret, self.data)

    def test_tampered_slot_and_whole_document(self):
        for field in ("wrapped_dek", "salt", "nonce", "slot_id"):
            doc = json.loads(self.data)
            slot = doc["slots"][1]
            slot[field] = str(uuid4()) if field == "slot_id" else flip(slot[field])
            with self.subTest(field=field), self.assertRaises(km.AuthenticationError):
                km.unlock_recovery(canonical(doc), self.code, **self.target)
        for field in ("mac", "slot_revision", "backup_context", "sibling"):
            doc = json.loads(self.data)
            if field == "mac":
                doc[field] = flip(doc[field])
            elif field == "slot_revision":
                doc[field] += 1
            elif field == "sibling":
                doc["slots"][0]["wrapped_dek"] = flip(doc["slots"][0]["wrapped_dek"])
            else:
                doc[field]["wrapped_root"] = flip(doc[field]["wrapped_root"])
            with self.subTest(field=field), self.assertRaises(km.AuthenticationError):
                km.unlock_recovery(canonical(doc), self.code, **self.target)

    def test_target_and_slot_substitution(self):
        for target in (dict(self.target, generation=8), dict(self.target, db_id=str(uuid4()))):
            with self.assertRaises(km.KeyFormatError):
                km.unlock_password(self.data, self.password, **target)
            doc = json.loads(self.data)
            doc.update(db_id=target["db_id"], key_generation=target["generation"])
            with self.assertRaises(km.AuthenticationError):
                km.unlock_recovery(canonical(doc), self.code, **target)
        other, _ = km.create_key_file(self.password, recovery_key=self.code)
        doc = json.loads(self.data)
        doc["slots"][1] = json.loads(other)["slots"][1]
        with self.assertRaises(km.AuthenticationError):
            km.unlock_recovery(canonical(doc), self.code, **self.target)

    def test_bad_kdf_before_derivation(self):
        with patch.object(km, "Argon2id") as kdf:
            for key, value in (("memory_kib", 65535), ("memory_kib", 131072), ("iterations", 2),
                               ("iterations", 4), ("lanes", True), ("lanes", 4), ("version", 16)):
                doc = json.loads(self.data)
                doc["slots"][0]["params"][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(km.KeyFormatError):
                    km.unlock_password(canonical(doc), self.password, **self.target)
            kdf.assert_not_called()

    def test_recovery_wire_interoperability(self):
        # Decode using the published wire contract, independent of the module's AAD builder.
        def decode(value):
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

        doc = json.loads(self.data)
        slot = doc["slots"][1]
        raw = base64.b32decode(self.code.replace("-", ""))[:32]
        header = {k: doc[k] for k in ("format_version", "purpose", "db_id", "key_generation")}
        aad = dict(header, aead="aes-256-gcm")
        for field in ("slot_id", "type", "kdf", "params", "salt", "nonce"):
            aad[field] = slot[field]
        kek = km._derive(raw, decode(slot["salt"]), b"hw/live/recovery/v1")
        recovered = AESGCM(kek).decrypt(decode(slot["nonce"]), decode(slot["wrapped_dek"]), canonical(aad))
        self.assertEqual(recovered, self.dek)
        context = doc["backup_context"]
        key = km._derive(self.dek, decode(context["salt"]), b"hw/live/backup-context/v1")
        root = AESGCM(key).decrypt(decode(context["nonce"]), decode(context["wrapped_root"]),
                                   canonical(dict(header, use="backup-context")))
        self.assertEqual(root, km._derive(raw, bytes.fromhex(doc["db_id"].replace("-", "")), b"hw/backup/root/v1"))

    def test_bad_format(self):
        for field, value in (("format_version", True), ("format_version", 2), ("purpose", "backup"),
                             ("db_id", []), ("slot_revision", 0), ("key_generation", 2**63),
                             ("slots", []), ("slots", [None]), ("slots", [{}]*3), ("extra", "x")):
            doc = json.loads(self.data)
            doc[field] = value
            with self.subTest(field=field), self.assertRaises(km.KeyFormatError):
                km.inspect_key_file(canonical(doc))
        for data in (b"", b"null", b"[]", b"{", b"\xff", b'{"a":1,"a":2}',
                     b" " * (km.MAX_FILE_BYTES + 1), b"["*2000 + b"]"*2000):
            with self.assertRaises(km.KeyFormatError):
                km.inspect_key_file(data)
        doc = json.loads(self.data)
        doc["slots"][1]["type"] = "developer"
        with self.assertRaises(km.KeyFormatError):
            km.inspect_key_file(canonical(doc))

    def test_password_policy_and_migration(self):
        self.assertIsNone(km.validate_new_password("12345678"))
        for invalid in ("1234567", "12345678\x00", "12345678\ud800"):
            with self.assertRaises(km.KeyManagerError):
                km.validate_new_password(invalid)
        self.assertIsNone(km.verify_legacy_password("abcd", "abcd"))
        with self.assertRaises(km.AuthenticationError):
            km.verify_legacy_password("abcd", "other")
        with self.assertRaises(km.KeyManagerError):
            km.create_key_file("abcd")
        with self.assertRaises(km.KeyManagerError):
            km.create_key_file("1234567")
        data, dek = km.create_key_file("12345678", **self.target)
        self.assertEqual(km.unlock_password(data, "12345678", **self.target), dek)
        data, dek = km.create_key_file("abcd", existing_password=True, **self.target)
        self.assertEqual(km.unlock_password(data, "abcd", **self.target), dek)

    def test_change_and_delete(self):
        new = km.change_slot(self.data, self.dek, "password", self.password+"2", **self.target)
        self.assertEqual(km.unlock_password(new, self.password+"2", **self.target), self.dek)
        self.assertEqual(km.unlock_recovery(new, self.code, **self.target), self.dek)
        with self.assertRaises(km.AuthenticationError):
            km.unlock_password(new, self.password, **self.target)
        with self.assertRaises(km.KeyManagerError):
            km.delete_slot(new, self.dek, "password", **self.target)
        single = km.delete_slot(new, self.dek, "recovery", **self.target)
        self.assertIsNone(km.inspect_key_file(single).recovery_slot_id)
        self.assertIsNone(json.loads(single)["backup_context"])
        with self.assertRaises(km.KeyManagerError):
            km.delete_slot(single, self.dek, "password", **self.target)
        with self.assertRaises(km.AuthenticationError):
            km.unlock_recovery(single, self.code, **self.target)
        code = km.generate_recovery_key()
        restored = km.change_slot(single, self.dek, "recovery", code, **self.target)
        self.assertEqual(km.inspect_key_file(restored).revision, 4)
        self.assertEqual(km.unlock_recovery(restored, code, **self.target), self.dek)
        with self.assertRaises(km.AuthenticationError):
            km.change_slot(new, bytes(32), "recovery", code, **self.target)

    def test_pdf_guide(self):
        import pypdfium2 as pdf
        from maeumnarae.core import recovery_pdf
        data = recovery_pdf.create(self.code)
        with pdf.PdfDocument(data) as guide:
            self.assertEqual(len(guide), 1)
            text = guide[0].get_textpage().get_text_range()
            self.assertIn('마음나래 복구 키', text)
            self.assertNotIn('QR 코드', text)
            self.assertIn(self.code, text)
            self.assertNotIn('HeartWings-Recovery', guide.get_metadata_dict()['Subject'])
            printed = next(line for line in text.splitlines() if line == self.code)
            self.assertEqual(km.unlock_recovery(self.data, printed, **self.target), self.dek)

    def test_replaced_key_no_longer_unlocks(self):
        changed = km.change_slot(self.data, self.dek, "recovery", km.generate_recovery_key(), **self.target)
        with self.assertRaises(km.AuthenticationError):
            km.unlock_recovery(changed, self.code, **self.target)

    def test_atomic_save_and_bounded_read(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/"synthetic.db.keyslots.json"
            km.save_key_file(path, self.data, self.dek, **self.target)
            replacement = km.delete_slot(self.data, self.dek, "recovery", **self.target)
            with self.assertRaises(km.KeyManagerError):
                km.save_key_file(path, replacement, self.dek, **self.target)
            for failure in ("fsync", "replace"):
                with patch.object(km.os, failure, side_effect=OSError()), self.assertRaises(km.KeyManagerError):
                    km.save_key_file(path, replacement, self.dek, replace_existing=True, **self.target)
                self.assertEqual(km.read_key_file(path), self.data)
                self.assertEqual(list(path.parent.iterdir()), [path])
            km.save_key_file(path, replacement, self.dek, replace_existing=True, **self.target)
            self.assertEqual(km.read_key_file(path), replacement)
            path.write_bytes(b"x"*(km.MAX_FILE_BYTES+1))
            with self.assertRaises(km.KeyFormatError):
                km.read_key_file(path)

    def test_public_vectors(self):
        # RFC 9106 §5.3, RFC 5869 A.1 (first 32 bytes), AES-256-GCM empty message.
        argon = Argon2id(salt=b"\x02"*16, length=32, iterations=3, lanes=4,
                         memory_cost=32, secret=b"\x03"*8, ad=b"\x04"*12)
        self.assertEqual(argon.derive(b"\x01"*32).hex(),
                         "0d640df58d78766c08c037a34a8b53c9d01ef0452d75b65eb52520e96b01e659")
        self.assertEqual(km._derive(b"\x0b"*22, bytes(range(13)), bytes(range(240,250))).hex(),
                         "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf")
        self.assertEqual(AESGCM(bytes(32)).encrypt(bytes(12), b"", b"").hex(),
                         "530f8afbc74536b9a963b4f1c4cb738b")
