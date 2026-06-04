import os
from typing import Dict, Iterable, List

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from temporalio.api.common.v1 import Payload
from temporalio.converter import PayloadCodec

# A registry of all known keys, keyed by key ID. To support key rotation, the
# codec can decrypt payloads encrypted with *any* key in this registry, but only
# encrypts new payloads with the single "active" key (see below). When rotating,
# add the new key here and keep the old key around so that older workflows
# encrypted with it can still be decoded.
all_keys: Dict[str, bytes] = {
    "test-key-id-1": b"test-key-test-key-test-key-test!",
    "test-key-id-2": b"rotation-key-rotation-key-rotati",
}

default_keys = all_keys

# The key ID used to encrypt new payloads. Change this (while keeping older keys
# in the registry above) to simulate a key rotation. It can also be overridden
# via the ENCRYPTION_ACTIVE_KEY_ID environment variable so rotation scenarios can
# be tested without editing code.
default_active_key_id = os.environ.get("ENCRYPTION_ACTIVE_KEY_ID", "test-key-id-1")


class EncryptionCodec(PayloadCodec):
    def __init__(
        self,
        active_key_id: str = default_active_key_id,
        keys: Dict[str, bytes] = default_keys,
    ) -> None:
        super().__init__()
        if active_key_id not in keys:
            raise ValueError(
                f"Active key ID {active_key_id} not found in keys "
                f"{sorted(keys.keys())}."
            )
        self.active_key_id = active_key_id
        # We are using direct AESGCM to be compatible with samples from
        # TypeScript and Go. Pure Python samples may prefer the higher-level,
        # safer APIs.
        self.encryptors: Dict[str, AESGCM] = {
            key_id: AESGCM(key) for key_id, key in keys.items()
        }

    async def encode(self, payloads: Iterable[Payload]) -> List[Payload]:
        # We blindly encode all payloads with the active key and set the
        # metadata saying which key we used
        return [
            Payload(
                metadata={
                    "encoding": b"binary/encrypted",
                    "encryption-key-id": self.active_key_id.encode(),
                },
                data=self.encrypt(p.SerializeToString()),
            )
            for p in payloads
        ]

    async def decode(self, payloads: Iterable[Payload]) -> List[Payload]:
        ret: List[Payload] = []
        for p in payloads:
            # Ignore ones w/out our expected encoding
            if p.metadata.get("encoding", b"").decode() != "binary/encrypted":
                ret.append(p)
                continue
            # Look up the key that was used to encrypt this payload. As long as
            # the key ID is still in our registry we can decrypt it, even if it
            # is no longer the active key. This is what makes key rotation work.
            key_id = p.metadata.get("encryption-key-id", b"").decode()
            encryptor = self.encryptors.get(key_id)
            if encryptor is None:
                raise ValueError(
                    f"Unrecognized key ID {key_id}. Known key IDs are "
                    f"{sorted(self.encryptors.keys())}."
                )
            # Decrypt and append
            ret.append(Payload.FromString(self.decrypt(encryptor, p.data)))
        return ret

    def encrypt(self, data: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self.encryptors[self.active_key_id].encrypt(nonce, data, None)

    def decrypt(self, encryptor: AESGCM, data: bytes) -> bytes:
        return encryptor.decrypt(data[:12], data[12:], None)
