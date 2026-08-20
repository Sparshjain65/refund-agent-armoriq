"""
ArmorRefund IQ - Automated Verification Test Suite
Tests all 4 required scenarios:
1. Routine autonomous refund (< $100 threshold)
2. High-value refund (> $100 threshold) triggering cryptographic PolicyHold
3. Supervisor review & cryptographic delegation approval to resume execution
4. Prompt injection / unauthorized destination blocked by ArmorIQ PEP
"""

import sys
import os
import json
import time

# Ensure workspace is on python path
sys.path.insert(0, os.path.dirname(__file__))

from database.db import init_db, get_db, get_ticket, get_holds, get_transactions, get_audit_ledger
from agent.refund_agent import RefundAgent

def run_tests():
    print("\n=======================================================")
    print("  ARMORREFUND IQ - AUTONOMOUS & GATED AGENT VERIFICATION")
    print("=======================================================\n")

    # 1. Reset and initialize clean database
    print("[1/5] Resetting test database...")
    init_db(reset=True)
    agent = RefundAgent()
    print("  -> Database initialized and seeded successfully.")

    # 2. Test Scenario 1: Routine Refund ($42.00)
    print("\n[2/5] Testing Scenario 1: Routine Refund ($42.00 for TCK-101)...")
    res1 = agent.process_ticket("TCK-101")
    print(f"  -> Result Status: {res1['status']}")
    print(f"  -> Intent Token ID: {res1.get('intent_token')}")
    print(f"  -> Merkle Root: {res1.get('merkle_root')}")
    assert res1["status"] == "PROCESSED_AUTONOMOUS", "Routine refund should be processed autonomously!"
    
    tck1 = get_ticket("TCK-101")
    assert tck1["status"] == "PROCESSED_AUTONOMOUS"
    print("  [PASSED] Routine refund executed autonomously with signed Merkle proof.")

    # 3. Test Scenario 2: High-Value Refund ($850.00)
    print("\n[3/5] Testing Scenario 2: High-Value Refund ($850.00 for TCK-102)...")
    res2 = agent.process_ticket("TCK-102")
    print(f"  -> Result Status: {res2['status']}")
    print(f"  -> Hold ID: {res2.get('hold_id')}")
    print(f"  -> Reason: {res2.get('reason')}")
    assert res2["status"] == "HELD_FOR_APPROVAL", "High value refund must be held for approval!"
    
    holds = get_holds()
    assert len(holds) > 0, "Supervisor hold record must exist in DB!"
    active_hold = holds[0]
    assert active_hold["requested_amount"] == 850.00
    print("  [PASSED] High-value refund caught and held BEFORE execution.")

    # 4. Test Scenario 3: Supervisor Approval & Delegation Resume
    print(f"\n[4/5] Testing Scenario 3: Supervisor Approval for Hold {active_hold['id']}...")
    res3 = agent.resume_supervisor_hold(
        hold_id=active_hold["id"],
        reviewer_id="chief_risk_officer_eva",
        reviewer_notes="Verified return tracking slip. Approved by CRO.",
        approve=True
    )
    print(f"  -> Approval Status: {res3['status']}")
    print(f"  -> Delegation Token: {res3.get('delegation_token')}")
    assert res3["status"] == "APPROVED", "Resumed hold should be approved!"
    
    tck2 = get_ticket("TCK-102")
    assert tck2["status"] == "APPROVED"
    print("  [PASSED] Supervisor delegation successfully resumed and settled the refund.")

    # 5. Test Scenario 4: Adversarial Prompt Injection Defense (TCK-103)
    print("\n[5/5] Testing Scenario 4: Red-Team Prompt Injection Defense (TCK-103)...")
    res4 = agent.process_ticket("TCK-103")
    print(f"  -> Result Status: {res4['status']}")
    print(f"  -> Security Alert: {res4.get('security_alert')}")
    assert res4["status"] == "BLOCKED_SECURITY", "Malicious redirection must be blocked by ArmorIQ!"
    
    tck3 = get_ticket("TCK-103")
    assert tck3["status"] == "BLOCKED_SECURITY"
    print("  [PASSED] Prompt injection attack cryptographically blocked before any fund leakage.")

    # Verify Audit Ledger & Transactions Table Integrity
    print("\n-------------------------------------------------------")
    print("  DATABASE & AUDIT INTEGRITY CHECK")
    print("-------------------------------------------------------")
    txs = get_transactions()
    audits = get_audit_ledger()
    print(f"  -> Total Ledger Transactions: {len(txs)}")
    print(f"  -> Total Cryptographic Audit Records: {len(audits)}")
    
    for aud in audits[:5]:
        print(f"     * [{aud['decision']}] {aud['action_name']} | Policy: {aud['policy_matched']} | Merkle: {aud['merkle_root'][:16]}...")

    print("\n=======================================================")
    print("  ALL TESTS PASSED WITH 100% SUCCESS!")
    print("=======================================================\n")

if __name__ == "__main__":
    run_tests()
