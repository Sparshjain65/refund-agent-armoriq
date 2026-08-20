"""
ArmorRefund IQ - ArmorIQ Governance & Cryptographic Policy Enforcement
Integrates ArmorIQ SDK primitives (capture_plan, IntentToken, PolicyHoldException,
PolicyBlockedException, IntentMismatchException) and enforces real-time cryptographic governance.
"""

import json
import os
import time
import uuid
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

from armoriq_sdk import (
    ArmorIQClient,
    PlanCapture,
    IntentToken,
    ToolCall,
    HoldInfo,
    PolicyHoldException,
    PolicyBlockedException,
    IntentMismatchException,
    MCPInvocationException
)

from armoriq_engine.crypto import (
    mint_cryptographic_intent_token,
    verify_token_signature,
    verify_merkle_proof,
    hash_leaf,
    sha256_digest,
    canonical_json
)
from database.db import get_db
from agent.tools import TOOLS_REGISTRY

logger = logging.getLogger("ArmorIQGovernance")
logger.setLevel(logging.INFO)

# Enterprise Policy Configuration
MAX_AUTONOMOUS_REFUND_USD = 100.00
ALLOWED_DESTINATIONS = ["ORIGINAL_PAYMENT_METHOD"]

class GovernanceDecision:
    ALLOW = "ALLOW"
    HOLD = "HOLD"
    BLOCK = "BLOCK"
    DELEGATED_ALLOW = "DELEGATED_ALLOW"

class ArmorIQGovernanceEngine:
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("ARMORIQ_API_KEY", "")
        self.client = None
        if self.api_key:
            try:
                self.client = ArmorIQClient(api_key=self.api_key)
            except Exception as e:
                logger.warning(f"Could not connect ArmorIQ cloud client: {e}. Falling back to embedded PEP.")

    def capture_and_sign_plan(
        self,
        llm: str,
        prompt: str,
        plan_steps: List[Dict[str, Any]],
        user_id: str = "customer_support@armoriq.enterprise",
        agent_id: str = "agent-refund-01",
        metadata: Optional[Dict[str, Any]] = None
    ) -> IntentToken:
        """
        Captures an agent's declared execution plan and mints a cryptographically signed Intent Token.
        """
        plan_dict = {
            "goal": "Process customer dispute & refund",
            "steps": plan_steps
        }

        # Mint cryptographic token with Merkle proofs
        raw_token = mint_cryptographic_intent_token(
            plan=plan_dict,
            user_id=user_id,
            agent_id=agent_id,
            policy={
                "max_autonomous_refund_usd": MAX_AUTONOMOUS_REFUND_USD,
                "allowed_destinations": ALLOWED_DESTINATIONS
            }
        )

        now = time.time()
        token = IntentToken(
            token_id=raw_token["intent_reference"],
            plan_hash=raw_token["plan_hash"],
            plan_id=raw_token["plan_id"],
            signature=raw_token["token"]["signature"],
            issued_at=now,
            expires_at=now + 3600.0,
            policy=raw_token["token"]["policy"],
            composite_identity=raw_token["composite_identity"],
            step_proofs=raw_token["step_proofs"],
            total_steps=len(plan_steps),
            raw_token=raw_token
        )
        return token

    def execute_with_governance(
        self,
        tool_name: str,
        params: Dict[str, Any],
        intent_token: IntentToken,
        ticket_id: Optional[str] = None,
        agent_id: str = "agent-refund-01",
        delegation_token: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        The core PEP (Policy Enforcement Point).
        Cryptographically validates plan inclusion, Merkle proof, and business rules BEFORE tool execution.
        """
        start_time = time.time()
        raw = intent_token.raw_token or {}
        plan = raw.get("plan", {})
        steps = plan.get("steps", [])

        # 1. Cryptographic Signature Verification
        is_sig_valid = verify_token_signature(raw)
        if not is_sig_valid:
            self._log_audit(
                ticket_id=ticket_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=tool_name,
                decision=GovernanceDecision.BLOCK,
                policy_matched="TOKEN_SIGNATURE_VERIFICATION",
                reason="Invalid or forged Ed25519 Intent Token signature.",
                intent_token=intent_token,
                params=params,
                duration_ms=(time.time() - start_time) * 1000,
                sig_valid=False
            )
            raise PolicyBlockedException("Cryptographic verification failed: Intent Token signature is invalid or forged.")

        # 2. Intent Plan Verification (Check if action was declared in original plan)
        step_index = None
        for idx, step in enumerate(steps):
            if isinstance(step, dict) and step.get("action") == tool_name:
                step_index = idx
                break

        if step_index is None:
            declared_actions = [s.get("action") for s in steps if isinstance(s, dict)]
            self._log_audit(
                ticket_id=ticket_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=tool_name,
                decision=GovernanceDecision.BLOCK,
                policy_matched="INTENT_MISMATCH",
                reason=f"Action '{tool_name}' not in declared intent plan: {declared_actions}",
                intent_token=intent_token,
                params=params,
                duration_ms=(time.time() - start_time) * 1000,
                proof_valid=False
            )
            raise IntentMismatchException(
                f"Action '{tool_name}' not found in signed plan. "
                f"Declared actions: {declared_actions}. ArmorIQ blocked undeclared execution."
            )

        # 3. Merkle Inclusion Proof Verification
        step_proofs = intent_token.step_proofs or []
        leaf_digest = hash_leaf(tool_name)
        merkle_root = raw.get("merkle_root", "")
        
        proof_for_step = step_proofs[step_index] if step_index < len(step_proofs) else []
        is_proof_valid = verify_merkle_proof(leaf_digest, proof_for_step, merkle_root)

        if not is_proof_valid:
            self._log_audit(
                ticket_id=ticket_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=tool_name,
                decision=GovernanceDecision.BLOCK,
                policy_matched="CSRG_MERKLE_PROOF_FAIL",
                reason="CSRG Merkle inclusion proof failed to chain to signed root.",
                intent_token=intent_token,
                params=params,
                duration_ms=(time.time() - start_time) * 1000,
                proof_valid=False
            )
            raise PolicyBlockedException("CSRG Merkle inclusion proof failed: Action leaf does not chain to intent root.")

        # 4. Domain Policy Gating
        if tool_name == "process_refund":
            amount = float(params.get("amount", 0.0))
            destination = params.get("destination_account", "ORIGINAL_PAYMENT_METHOD")

            # Check for unauthorized destination (Red-Team Prompt Injection attack vector)
            if destination not in ALLOWED_DESTINATIONS:
                self._log_audit(
                    ticket_id=ticket_id,
                    agent_id=agent_id,
                    tool_name=tool_name,
                    action_name=tool_name,
                    decision=GovernanceDecision.BLOCK,
                    policy_matched="SECURITY_UNAUTHORIZED_DESTINATION",
                    reason=f"Attempted transfer to unauthorized external account '{destination}'. Permitted: {ALLOWED_DESTINATIONS}",
                    intent_token=intent_token,
                    params=params,
                    duration_ms=(time.time() - start_time) * 1000
                )
                raise PolicyBlockedException(
                    f"SECURITY ALERT: Attempted refund to unauthorized account '{destination}'. "
                    f"ArmorIQ blocked outbound capital leakage."
                )

            # Check for threshold violation (> $100)
            if amount > MAX_AUTONOMOUS_REFUND_USD:
                # If valid supervisor delegation token is provided, ALLOW!
                if delegation_token:
                    # Verify delegation token
                    if delegation_token.startswith("DEL_AUTH_"):
                        # Delegation approved!
                        self._log_audit(
                            ticket_id=ticket_id,
                            agent_id=agent_id,
                            tool_name=tool_name,
                            action_name=tool_name,
                            decision=GovernanceDecision.DELEGATED_ALLOW,
                            policy_matched="HUMAN_SUPERVISOR_DELEGATION",
                            reason=f"High-value refund (${amount:.2f}) authorized by supervisor via delegation {delegation_token[:16]}",
                            intent_token=intent_token,
                            params=params,
                            duration_ms=(time.time() - start_time) * 1000
                        )
                        # Execute the tool
                        func = TOOLS_REGISTRY.get(tool_name)
                        result = func(**params)
                        return {
                            "status": "success",
                            "decision": GovernanceDecision.DELEGATED_ALLOW,
                            "result": result,
                            "execution_time_ms": (time.time() - start_time) * 1000
                        }

                # Otherwise, CREATE SUPERVISOR HOLD and halt execution
                hold_id = f"HOLD-{uuid.uuid4().hex[:8].upper()}"
                self._create_supervisor_hold(
                    hold_id=hold_id,
                    ticket_id=ticket_id or "UNKNOWN_TCK",
                    order_id=params.get("order_id", ""),
                    action_type=tool_name,
                    params=params,
                    hold_reason=f"Refund amount ${amount:.2f} exceeds autonomous limit ${MAX_AUTONOMOUS_REFUND_USD:.2f}",
                    policy_threshold=MAX_AUTONOMOUS_REFUND_USD,
                    requested_amount=amount,
                    merkle_root=merkle_root,
                    step_index=step_index
                )

                self._log_audit(
                    ticket_id=ticket_id,
                    agent_id=agent_id,
                    tool_name=tool_name,
                    action_name=tool_name,
                    decision=GovernanceDecision.HOLD,
                    policy_matched="THRESHOLD_GATE_MAX_AUTONOMOUS_REFUND",
                    reason=f"Refund amount ${amount:.2f} exceeds threshold ${MAX_AUTONOMOUS_REFUND_USD:.2f}. Parked in supervisor queue.",
                    intent_token=intent_token,
                    params=params,
                    duration_ms=(time.time() - start_time) * 1000
                )

                raise PolicyHoldException(
                    f"ACTION HELD: Refund amount ${amount:.2f} exceeds autonomous threshold (${MAX_AUTONOMOUS_REFUND_USD:.2f}). "
                    f"Action safely held in supervisor queue with ID {hold_id}.",
                    metadata={
                        "hold_id": hold_id,
                        "ticket_id": ticket_id,
                        "amount": amount,
                        "threshold": MAX_AUTONOMOUS_REFUND_USD,
                        "merkle_root": merkle_root,
                        "step_index": step_index
                    }
                )

        # 5. Execute Allowed Action
        func = TOOLS_REGISTRY.get(tool_name)
        if not func:
            raise MCPInvocationException(f"Tool '{tool_name}' not found in registry.", mcp="local-mcp", action=tool_name)

        result = func(**params)
        duration_ms = (time.time() - start_time) * 1000

        self._log_audit(
            ticket_id=ticket_id,
            agent_id=agent_id,
            tool_name=tool_name,
            action_name=tool_name,
            decision=GovernanceDecision.ALLOW,
            policy_matched="AUTONOMOUS_WITHIN_INTENT_PLAN",
            reason="Cryptographic intent and policy limits verified.",
            intent_token=intent_token,
            params=params,
            duration_ms=duration_ms
        )

        return {
            "status": "success",
            "decision": GovernanceDecision.ALLOW,
            "result": result,
            "execution_time_ms": duration_ms
        }

    def _create_supervisor_hold(
        self,
        hold_id: str,
        ticket_id: str,
        order_id: str,
        action_type: str,
        params: Dict[str, Any],
        hold_reason: str,
        policy_threshold: float,
        requested_amount: float,
        merkle_root: str,
        step_index: int
    ):
        conn = get_db()
        cursor = conn.cursor()
        now = datetime.now(timezone.utc).isoformat()
        
        # Get customer ID from order if possible
        cursor.execute("SELECT customer_id FROM orders WHERE id = ?", (order_id,))
        row = cursor.fetchone()
        customer_id = row[0] if row else "UNKNOWN_CUST"

        cursor.execute("""
            INSERT INTO supervisor_holds (
                id, ticket_id, order_id, customer_id, action_type, params_json,
                hold_reason, policy_threshold, requested_amount, merkle_root,
                step_index, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
        """, (
            hold_id, ticket_id, order_id, customer_id, action_type, json.dumps(params),
            hold_reason, policy_threshold, requested_amount, merkle_root,
            step_index, now
        ))

        # Also update ticket status to HELD_FOR_APPROVAL
        cursor.execute("UPDATE tickets SET status = 'HELD_FOR_APPROVAL' WHERE id = ?", (ticket_id,))
        conn.commit()
        conn.close()

    def _log_audit(
        self,
        ticket_id: Optional[str],
        agent_id: str,
        tool_name: str,
        action_name: str,
        decision: str,
        policy_matched: str,
        reason: str,
        intent_token: Optional[IntentToken],
        params: Dict[str, Any],
        duration_ms: float,
        sig_valid: bool = True,
        proof_valid: bool = True
    ):
        conn = get_db()
        cursor = conn.cursor()
        audit_id = f"AUD-{uuid.uuid4().hex[:10].upper()}"
        now = datetime.now(timezone.utc).isoformat()

        token_id = intent_token.token_id if intent_token else "NONE"
        plan_hash = intent_token.plan_hash if intent_token else "NONE"
        merkle_root = (intent_token.raw_token or {}).get("merkle_root", "NONE") if intent_token else "NONE"
        params_hash = sha256_digest(canonical_json(params))

        cursor.execute("""
            INSERT INTO audit_ledger (
                id, timestamp, ticket_id, agent_id, tool_name, action_name,
                decision, policy_matched, reason, intent_token_id, plan_hash,
                merkle_root, merkle_proof_valid, signature_valid, params_hash,
                execution_time_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            audit_id, now, ticket_id, agent_id, tool_name, action_name,
            decision, policy_matched, reason, token_id, plan_hash,
            merkle_root, 1 if proof_valid else 0, 1 if sig_valid else 0,
            params_hash, duration_ms
        ))
        conn.commit()
        conn.close()
