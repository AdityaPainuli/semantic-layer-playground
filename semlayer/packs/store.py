"""Keeps every pack version, its signature, and which ones are in use. A pack that was changed after signing is refused."""

import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from semlayer import config
from semlayer.packs.envelope import fingerprint


class Refused(Exception):
    pass


def signing_key():
    """The admin's key. Made on first use and kept out of the repo."""
    path = config.KEYS / "admin.pem"
    if not path.exists():
        config.KEYS.mkdir(exist_ok=True)
        path.write_bytes(
            Ed25519PrivateKey.generate().private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        path.chmod(0o600)
    return serialization.load_pem_private_key(path.read_bytes(), None)


def raw(public_key):
    return public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def sign_and_install(db, packs, record_sha, signer):
    """Save, sign and start using these packs together, or none of them."""
    key = signing_key()
    with db.transaction():
        for pack in packs:
            sha = fingerprint(pack)
            taken = db.execute(
                "select sha256 from pack_revisions where kind = %s and id = %s and version = %s",
                [pack["kind"], pack["id"], pack["version"]],
            ).fetchone()
            if taken and taken["sha256"] != sha:
                raise Refused(f"{pack['kind']} {pack['id']}@{pack['version']} exists with other content")
            if not taken:
                db.execute(
                    "insert into pack_revisions (sha256, kind, id, version, pack) values (%s, %s, %s, %s, %s)",
                    [sha, pack["kind"], pack["id"], pack["version"], json.dumps(pack)],
                )
            signature = key.sign(f"{sha}:{record_sha}".encode()).hex()
            db.execute(
                "insert into pack_signatures (sha256, signer, record_sha256, public_key, signature) values (%s, %s, %s, %s, %s) on conflict (sha256, signer) do nothing",
                [sha, signer, record_sha, raw(key.public_key()), signature],
            )
            db.execute(
                "insert into workspace_installs (workspace, kind, id, sha256) values (%s, %s, %s, %s) on conflict (workspace, kind, id) do update set sha256 = excluded.sha256, installed_at = now()",
                [config.WORKSPACE["workspace"], pack["kind"], pack["id"], sha],
            )


def installed(db):
    """The packs in use: {(kind, id): pack}. Checks fingerprint and signature every time they are loaded."""
    trusted, out = raw(signing_key().public_key()), {}
    rows = db.execute(
        "select i.kind, i.id, i.sha256, r.pack, s.record_sha256, s.signature, s.public_key from workspace_installs i join pack_revisions r using (sha256) "
        "left join pack_signatures s using (sha256) where i.workspace = %s order by i.kind, i.id",
        [config.WORKSPACE["workspace"]],
    )
    for r in rows:
        name = f"{r['kind']} {r['id']}"
        if fingerprint(r["pack"]) != r["sha256"]:
            raise Refused(f"{name} was changed after it was signed")
        if r["public_key"] != trusted:
            raise Refused(f"{name} is not signed by this workspace's admin")
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(r["public_key"])).verify(
                bytes.fromhex(r["signature"]), f"{r['sha256']}:{r['record_sha256']}".encode()
            )
        except InvalidSignature:
            raise Refused(f"the signature on {name} does not fit") from None
        out[(r["kind"], r["id"])] = r["pack"]
    return out
