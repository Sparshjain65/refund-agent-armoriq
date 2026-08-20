"""
ArmorRefund IQ - Cryptographic Engine
Implements Ed25519 signature minting & verification, SHA-256 CSRG Merkle tree construction,
inclusion proof generation, and tamper validation adhering to ArmorIQ specifications.
"""

import json
import hashlib
import binascii
import time
from typing import Dict, Any, List, Tuple, Optional
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

# Fixed master keypair for verifiable demo reproducibility, or dynamic generation
DEMO_PRIVATE_KEY_HEX = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
_priv_bytes = binascii.unhexlify(DEMO_PRIVATE_KEY_HEX)
MASTER_PRIVATE_KEY = Ed25519PrivateKey.from_private_bytes(_priv_bytes)
MASTER_PUBLIC_KEY = MASTER_PRIVATE_KEY.public_key()
MASTER_PUBLIC_KEY_HEX = MASTER_PUBLIC_KEY.public_bytes_raw().hex()

def canonical_json(payload: Any) -> bytes:
    """Canonical JSON matching ArmorIQ IAP specification."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")

def sha256_digest(data: bytes) -> str:
    """Returns hexadecimal SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()

def hash_leaf(action: str) -> str:
    """Compute leaf digest for an action step in the CSRG plan, matching ArmorIQ standard."""
    value_str = json.dumps(action, separators=(",", ":"))
    return sha256_digest(value_str.encode("utf-8"))

def build_merkle_tree(leaves: List[str]) -> Tuple[str, List[List[str]]]:
    """
    Build a binary Merkle tree over the list of leaf digests.
    Returns (merkle_root_hex, tree_levels).
    """
    if not leaves:
        empty_root = sha256_digest(b"empty_tree")
        return empty_root, [[empty_root]]

    # Ensure even number of leaves by duplicating last leaf if odd
    current_level = list(leaves)
    tree_levels = [list(current_level)]

    while len(current_level) > 1:
        next_level = []
        for i in range(0, len(current_level), 2):
            left = current_level[i]
            right = current_level[i + 1] if i + 1 < len(current_level) else left
            combined = sha256_digest((left + right).encode("utf-8"))
            next_level.append(combined)
        current_level = next_level
        tree_levels.append(list(current_level))

    merkle_root = tree_levels[-1][0]
    return merkle_root, tree_levels

def generate_merkle_proof(tree_levels: List[List[str]], leaf_index: int) -> List[Dict[str, str]]:
    """
    Generate Merkle inclusion proof for a specific leaf index.
    Returns array of sibling hashes with position ('left' | 'right').
    """
    proof = []
    idx = leaf_index

    for level in tree_levels[:-1]:
        if idx % 2 == 0:
            # Current node is left child -> sibling is right
            sibling_idx = idx + 1 if idx + 1 < len(level) else idx
            proof.append({"position": "right", "hash": level[sibling_idx]})
        else:
            # Current node is right child -> sibling is left
            sibling_idx = idx - 1
            proof.append({"position": "left", "hash": level[sibling_idx]})
        idx = idx // 2

    return proof

def verify_merkle_proof(leaf_hash: str, proof: List[Dict[str, str]], expected_root: str) -> bool:
    """
    Verify that a leaf hash belongs to the expected Merkle root using the inclusion proof.
    """
    current = leaf_hash
    for step in proof:
        sibling = step["hash"]
        pos = step.get("position", "right")
        if pos == "right":
            current = sha256_digest((current + sibling).encode("utf-8"))
        else:
            current = sha256_digest((sibling + current).encode("utf-8"))
    return current == expected_root

def mint_cryptographic_intent_token(
    plan: Dict[str, Any],
    user_id: str = "customer_support@armoriq.enterprise",
    agent_id: str = "agent-refund-01",
    policy: Optional[Dict[str, Any]] = None,
    validity_seconds: float = 3600.0
) -> Dict[str, Any]:
    """
    Mint a fully cryptographically signed Intent Token with CSRG Merkle Tree & proofs.
    """
    steps = plan.get("steps", [])
    leaf_digests = [hash_leaf(s.get("action", "")) for s in steps]
    merkle_root, tree_levels = build_merkle_tree(leaf_digests)

    plan_hash = sha256_digest(canonical_json(plan))
    now = time.time()
    expires_at = now + validity_seconds

    policy_payload = policy or {
        "max_autonomous_refund_usd": 100.0,
        "allowed_destinations": ["ORIGINAL_PAYMENT_METHOD"],
        "require_supervisor_above": 100.0
    }

    # Payload for Ed25519 signature
    sign_payload = {
        "plan_hash": plan_hash,
        "merkle_root": merkle_root,
        "issued_at": now,
        "expires_at": expires_at,
        "policy": policy_payload,
        "identity": user_id,
        "public_key": MASTER_PUBLIC_KEY_HEX,
        "version": "csrg-v2",
        "allowed_operations": [s.get("action") for s in steps],
        "resource_scope": "orders/*"
    }

    sig_bytes = MASTER_PRIVATE_KEY.sign(canonical_json(sign_payload))
    signature_hex = sig_bytes.hex()

    step_proofs = [generate_merkle_proof(tree_levels, i) for i in range(len(steps))]

    intent_token = {
        "success": True,
        "intent_reference": f"intent_{plan_hash[:12]}_{int(now)}",
        "plan_id": f"plan_{plan_hash[:8]}",
        "plan_hash": plan_hash,
        "merkle_root": merkle_root,
        "composite_identity": f"{user_id}::{agent_id}",
        "step_proofs": step_proofs,
        "token": {
            "public_key": MASTER_PUBLIC_KEY_HEX,
            "signature": signature_hex,
            "plan_hash": plan_hash,
            "merkle_root": merkle_root,
            "issued_at": now,
            "expires_at": expires_at,
            "policy": policy_payload,
            "identity": user_id,
            "version": "csrg-v2",
            "allowed_operations": [s.get("action") for s in steps],
            "resource_scope": "orders/*"
        },
        "plan": plan
    }

    return intent_token

def verify_token_signature(token_dict: Dict[str, Any]) -> bool:
    """Verifies the Ed25519 signature on an intent token."""
    try:
        t = token_dict.get("token", {})
        pub_key_hex = t.get("public_key")
        sig_hex = t.get("signature")
        if not pub_key_hex or not sig_hex:
            return False

        sign_payload = {
            "plan_hash": t.get("plan_hash"),
            "merkle_root": t.get("merkle_root"),
            "issued_at": t.get("issued_at"),
            "expires_at": t.get("expires_at"),
            "policy": t.get("policy"),
            "identity": t.get("identity"),
            "public_key": t.get("public_key"),
            "version": t.get("version"),
            "allowed_operations": t.get("allowed_operations"),
            "resource_scope": t.get("resource_scope")
        }

        pub_key_bytes = binascii.unhexlify(pub_key_hex)
        pub_key = Ed25519PublicKey.from_public_bytes(pub_key_bytes)
        pub_key.verify(binascii.unhexlify(sig_hex), canonical_json(sign_payload))
        return True
    except Exception:
        return False
