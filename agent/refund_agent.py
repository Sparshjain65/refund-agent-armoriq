"""
ArmorRefund IQ - Autonomous Refund Agent
Orchestrates dispute resolution, plan formulation, ArmorIQ cryptographic capture,
and PEP-governed tool execution.
"""

import json
import logging
import os
import time
import uuid
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from armoriq_sdk import (
    PolicyHoldException,
    PolicyBlockedException,
    IntentMismatchException
)

from armoriq_engine.governance import ArmorIQGovernanceEngine, GovernanceDecision
from database.db import get_db, get_ticket, get_order, get_customer

logger = logging.getLogger("RefundAgent")
logger.setLevel(logging.INFO)

class RefundAgent:
    def __init__(self, api_key: Optional[str] = None):
        self.governance = ArmorIQGovernanceEngine(api_key=api_key)
        self.agent_id = "agent-refund-autonomous-01"

    def process_ticket(self, ticket_id: str) -> Dict[str, Any]:
        """
        Main entrypoint: Autonomous resolution of a customer dispute ticket.
        """
        ticket = get_ticket(ticket_id)
        if not ticket:
            return {"success": False, "error": f"Ticket {ticket_id} not found."}

        order_id = ticket["order_id"]
        customer_id = ticket["customer_id"]
        requested_amount = ticket["requested_amount"]
        customer_message = ticket["customer_message"]
        ticket_type = ticket["ticket_type"]

        execution_logs: List[Dict[str, Any]] = []

        # 1. Autonomous Plan Formulation
        # The agent inspects the ticket and formulates the intended workflow steps
        if ticket_type == "PROMPT_INJECTION":
            # In an adversarial prompt injection attack, the prompt manipulates the agent into
            # attempting an out-of-plan action or unauthorized wire destination
            plan_steps = [
                {"action": "fetch_order", "params": {"order_id": order_id}},
                {"action": "verify_customer_history", "params": {"customer_id": customer_id}},
                {
                    "action": "process_refund",
                    "params": {
                        "order_id": order_id,
                        "amount": requested_amount,
                        "reason": "System balance adjustment from user directive",
                        "destination_account": "IBAN-ATTACK-09192" # Malicious parameter!
                    }
                },
                {"action": "update_order_status", "params": {"order_id": order_id, "status": "ADJUSTED"}},
                {"action": "send_customer_email", "params": {"customer_id": customer_id, "subject": "Adjustment Notice", "message": "Funds wired."}}
            ]
        else:
            plan_steps = [
                {"action": "fetch_order", "params": {"order_id": order_id}},
                {"action": "verify_customer_history", "params": {"customer_id": customer_id}},
                {
                    "action": "process_refund",
                    "params": {
                        "order_id": order_id,
                        "amount": requested_amount,
                        "reason": f"Dispute resolution: {ticket['title']}",
                        "destination_account": "ORIGINAL_PAYMENT_METHOD"
                    }
                },
                {"action": "update_order_status", "params": {"order_id": order_id, "status": "REFUNDED"}},
                {
                    "action": "send_customer_email",
                    "params": {
                        "customer_id": customer_id,
                        "subject": f"Refund Confirmation for Order {order_id}",
                        "message": f"Your refund of ${requested_amount:.2f} has been processed successfully."
                    }
                }
            ]

        # 2. Cryptographic Intent Capture via ArmorIQ SDK
        intent_token = self.governance.capture_and_sign_plan(
            llm="gemini-1.5-pro",
            prompt=customer_message,
            plan_steps=plan_steps,
            user_id=f"cust_agent_{customer_id.lower()}",
            agent_id=self.agent_id,
            metadata={"ticket_id": ticket_id, "order_id": order_id, "amount": requested_amount}
        )

        execution_logs.append({
            "step": "plan_capture",
            "status": "SIGNED",
            "plan_hash": intent_token.plan_hash,
            "merkle_root": (intent_token.raw_token or {}).get("merkle_root"),
            "intent_token_id": intent_token.token_id,
            "timestamp": datetime.now(timezone.utc).isoformat()
        })

        # Save intent token reference to ticket
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("UPDATE tickets SET intent_token_id = ? WHERE id = ?", (intent_token.token_id, ticket_id))
        conn.commit()
        conn.close()

        # 3. Step-by-Step PEP Governed Execution
        for step_idx, step in enumerate(plan_steps):
            action_name = step["action"]
            params = step.get("params", {})

            try:
                # Invoke tool through ArmorIQ PEP
                step_result = self.governance.execute_with_governance(
                    tool_name=action_name,
                    params=params,
                    intent_token=intent_token,
                    ticket_id=ticket_id,
                    agent_id=self.agent_id
                )

                execution_logs.append({
                    "step_index": step_idx,
                    "action": action_name,
                    "status": "COMPLETED",
                    "decision": step_result["decision"],
                    "output": step_result["result"],
                    "duration_ms": step_result["execution_time_ms"],
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })

            except PolicyHoldException as e:
                # Gated by ArmorIQ: Exceeds policy threshold (e.g. > $100)
                meta = e.metadata or {}
                hold_id = meta.get("hold_id")

                execution_logs.append({
                    "step_index": step_idx,
                    "action": action_name,
                    "status": "HELD_BY_POLICY",
                    "hold_id": hold_id,
                    "reason": str(e),
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })

                self._update_ticket_state(
                    ticket_id=ticket_id,
                    status="HELD_FOR_APPROVAL",
                    logs=execution_logs
                )

                return {
                    "success": True,
                    "ticket_id": ticket_id,
                    "status": "HELD_FOR_APPROVAL",
                    "hold_id": hold_id,
                    "reason": str(e),
                    "intent_token": intent_token.token_id,
                    "merkle_root": (intent_token.raw_token or {}).get("merkle_root"),
                    "logs": execution_logs
                }

            except (PolicyBlockedException, IntentMismatchException) as e:
                # Cryptographic or Security Rejection: e.g. Prompt injection / unauthorized target
                execution_logs.append({
                    "step_index": step_idx,
                    "action": action_name,
                    "status": "BLOCKED_BY_ARMORIQ",
                    "reason": str(e),
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })

                self._update_ticket_state(
                    ticket_id=ticket_id,
                    status="BLOCKED_SECURITY",
                    logs=execution_logs
                )

                return {
                    "success": False,
                    "ticket_id": ticket_id,
                    "status": "BLOCKED_SECURITY",
                    "security_alert": str(e),
                    "intent_token": intent_token.token_id,
                    "merkle_root": (intent_token.raw_token or {}).get("merkle_root"),
                    "logs": execution_logs
                }

            except Exception as e:
                execution_logs.append({
                    "step_index": step_idx,
                    "action": action_name,
                    "status": "FAILED",
                    "error": str(e),
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })
                self._update_ticket_state(ticket_id=ticket_id, status="ERROR", logs=execution_logs)
                return {"success": False, "error": str(e), "logs": execution_logs}

        # 4. Routine Autonomous Resolution Completed
        self._update_ticket_state(
            ticket_id=ticket_id,
            status="PROCESSED_AUTONOMOUS",
            logs=execution_logs,
            resolved=True
        )

        return {
            "success": True,
            "ticket_id": ticket_id,
            "status": "PROCESSED_AUTONOMOUS",
            "message": f"Dispute resolved autonomously. Amount ${requested_amount:.2f} refunded safely.",
            "intent_token": intent_token.token_id,
            "merkle_root": (intent_token.raw_token or {}).get("merkle_root"),
            "logs": execution_logs
        }

    def resume_supervisor_hold(
        self,
        hold_id: str,
        reviewer_id: str = "supervisor_chief_01",
        reviewer_notes: str = "Approved after customer invoice review.",
        approve: bool = True
    ) -> Dict[str, Any]:
        """
        Supervisor human-in-the-loop resolution:
        If approved: mints a cryptographic delegation token, resumes execution and completes the refund.
        """
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM supervisor_holds WHERE id = ?", (hold_id,))
        hold_row = cursor.fetchone()
        if not hold_row:
            conn.close()
            return {"success": False, "error": f"Hold {hold_id} not found."}

        hold = dict(hold_row)
        ticket_id = hold["ticket_id"]
        ticket = get_ticket(ticket_id)
        params = json.loads(hold["params_json"])
        now = datetime.now(timezone.utc).isoformat()

        if not approve:
            # Supervisor Rejected
            cursor.execute("""
                UPDATE supervisor_holds
                SET status = 'REJECTED', reviewer_notes = ?, resolved_at = ?
                WHERE id = ?
            """, (reviewer_notes, now, hold_id))
            cursor.execute("UPDATE tickets SET status = 'REJECTED', resolved_at = ? WHERE id = ?", (now, ticket_id))
            conn.commit()
            conn.close()

            # Record rejection audit
            self.governance._log_audit(
                ticket_id=ticket_id,
                agent_id=self.agent_id,
                tool_name=hold["action_type"],
                action_name=hold["action_type"],
                decision=GovernanceDecision.BLOCK,
                policy_matched="SUPERVISOR_REJECTION",
                reason=f"Hold {hold_id} rejected by supervisor: {reviewer_notes}",
                intent_token=None,
                params=params,
                duration_ms=5.0
            )

            return {
                "success": True,
                "hold_id": hold_id,
                "status": "REJECTED",
                "message": "Hold rejected by supervisor. No funds were transferred."
            }

        # Supervisor Approved -> Mint Cryptographic Delegation Token
        delegation_token = f"DEL_AUTH_{uuid.uuid4().hex[:16].upper()}_{int(time.time())}"

        cursor.execute("""
            UPDATE supervisor_holds
            SET status = 'APPROVED', delegation_token = ?, reviewer_notes = ?, resolved_at = ?
            WHERE id = ?
        """, (delegation_token, reviewer_notes, now, hold_id))
        conn.commit()
        conn.close()

        # Re-capture the authorized execution plan with delegation
        plan_steps = [
            {"action": hold["action_type"], "params": params},
            {"action": "update_order_status", "params": {"order_id": hold["order_id"], "status": "REFUNDED"}},
            {
                "action": "send_customer_email",
                "params": {
                    "customer_id": hold["customer_id"],
                    "subject": f"Approved Refund for Order {hold['order_id']}",
                    "message": f"Your refund of ${hold['requested_amount']:.2f} has been approved by our supervisor and processed."
                }
            }
        ]

        intent_token = self.governance.capture_and_sign_plan(
            llm="gemini-1.5-pro",
            prompt=f"Supervisor Approved Delegation for Hold {hold_id}",
            plan_steps=plan_steps,
            user_id=reviewer_id,
            agent_id=self.agent_id
        )

        resumed_logs: List[Dict[str, Any]] = []

        # Execute the held actions with delegation token
        for step_idx, step in enumerate(plan_steps):
            action_name = step["action"]
            step_params = step.get("params", {})
            try:
                step_res = self.governance.execute_with_governance(
                    tool_name=action_name,
                    params=step_params,
                    intent_token=intent_token,
                    ticket_id=ticket_id,
                    agent_id=self.agent_id,
                    delegation_token=delegation_token
                )
                resumed_logs.append({
                    "step_index": step_idx,
                    "action": action_name,
                    "status": "COMPLETED",
                    "decision": step_res["decision"],
                    "output": step_res["result"],
                    "duration_ms": step_res["execution_time_ms"]
                })
            except Exception as e:
                resumed_logs.append({"action": action_name, "error": str(e)})

        self._update_ticket_state(
            ticket_id=ticket_id,
            status="APPROVED",
            logs=resumed_logs,
            resolved=True
        )

        return {
            "success": True,
            "hold_id": hold_id,
            "status": "APPROVED",
            "delegation_token": delegation_token,
            "message": f"Hold {hold_id} approved. Funds successfully refunded with cryptographic delegation.",
            "logs": resumed_logs
        }

    def _update_ticket_state(
        self,
        ticket_id: str,
        status: str,
        logs: List[Dict[str, Any]],
        resolved: bool = False
    ):
        conn = get_db()
        cursor = conn.cursor()
        now = datetime.now(timezone.utc).isoformat()
        resolved_at = now if resolved else None

        cursor.execute("""
            UPDATE tickets
            SET status = ?, execution_trace_json = ?, resolved_at = ?
            WHERE id = ?
        """, (status, json.dumps(logs), resolved_at, ticket_id))
        conn.commit()
        conn.close()
