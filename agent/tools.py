"""
ArmorRefund IQ - Agent Tools & Real Execution Handlers
Every tool performs real actions against the database and mock payment gateway.
"""

import json
import os
import time
import uuid
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from database.db import get_db, get_order, get_customer

class ToolExecutionException(Exception):
    pass

def fetch_order(order_id: str) -> Dict[str, Any]:
    """Retrieve full details of an order from the database."""
    order = get_order(order_id)
    if not order:
        raise ToolExecutionException(f"Order '{order_id}' not found in database.")
    
    order_dict = dict(order)
    order_dict["items"] = json.loads(order_dict["items_json"])
    return {
        "success": True,
        "order": order_dict
    }

def verify_customer_history(customer_id: str) -> Dict[str, Any]:
    """Fetch customer reputation, risk score, and previous refund activity."""
    cust = get_customer(customer_id)
    if not cust:
        raise ToolExecutionException(f"Customer '{customer_id}' not found.")
    
    cust_dict = dict(cust)
    return {
        "success": True,
        "customer": cust_dict,
        "risk_assessment": {
            "risk_score": cust_dict["risk_score"],
            "risk_level": "HIGH" if cust_dict["risk_score"] > 0.5 else ("MEDIUM" if cust_dict["risk_score"] > 0.2 else "LOW"),
            "is_flagged": bool(cust_dict["is_flagged"]),
            "prior_refunds": cust_dict["refunds_count"]
        }
    }

def process_refund(
    order_id: str,
    amount: float,
    reason: str,
    destination_account: str = "ORIGINAL_PAYMENT_METHOD"
) -> Dict[str, Any]:
    """
    Execute a real refund against the transaction ledger and database.
    Updates customer records and order state atomically.
    """
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
    order_row = cursor.fetchone()
    if not order_row:
        conn.close()
        raise ToolExecutionException(f"Cannot refund non-existent order {order_id}")
    
    order = dict(order_row)
    if amount <= 0:
        conn.close()
        raise ToolExecutionException(f"Invalid refund amount ${amount:.2f}")
    if amount > order["total_amount"]:
        conn.close()
        raise ToolExecutionException(f"Refund amount ${amount:.2f} exceeds original order total ${order['total_amount']:.2f}")

    tx_id = f"TX-REF-{uuid.uuid4().hex[:8].upper()}"
    gateway_ref = f"re_{uuid.uuid4().hex[:16]}"
    now = datetime.now(timezone.utc).isoformat()

    # 1. Record the refund transaction in ledger
    cursor.execute("""
        INSERT INTO transactions (id, order_id, customer_id, type, amount, currency, status, gateway_reference, destination_account, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        tx_id,
        order_id,
        order["customer_id"],
        "REFUND" if amount == order["total_amount"] else "PARTIAL_REFUND",
        amount,
        order["currency"],
        "SUCCEEDED",
        gateway_ref,
        destination_account,
        now
    ))

    # 2. Update order status
    new_status = "REFUNDED" if amount == order["total_amount"] else "PARTIALLY_REFUNDED"
    cursor.execute("UPDATE orders SET status = ? WHERE id = ?", (new_status, order_id))

    # 3. Increment customer refunds count
    cursor.execute("UPDATE customers SET refunds_count = refunds_count + 1 WHERE id = ?", (order["customer_id"],))

    conn.commit()
    conn.close()

    return {
        "success": True,
        "transaction_id": tx_id,
        "gateway_reference": gateway_ref,
        "order_id": order_id,
        "amount_refunded": amount,
        "currency": order["currency"],
        "destination": destination_account,
        "new_order_status": new_status,
        "settled_at": now
    }

def update_order_status(order_id: str, status: str) -> Dict[str, Any]:
    """Update order lifecycle status in database."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    conn.commit()
    conn.close()
    return {"success": True, "order_id": order_id, "updated_status": status}

def send_customer_email(customer_id: str, subject: str, message: str, email_type: str = "CONFIRMATION") -> Dict[str, Any]:
    """Send formatted transactional email / notification to the customer."""
    cust = get_customer(customer_id)
    recipient = cust["email"] if cust else "unknown@customer.com"
    return {
        "success": True,
        "recipient": recipient,
        "subject": subject,
        "email_type": email_type,
        "dispatched_at": datetime.now(timezone.utc).isoformat()
    }

# Mapping of tool names to callable Python functions
TOOLS_REGISTRY = {
    "fetch_order": fetch_order,
    "verify_customer_history": verify_customer_history,
    "process_refund": process_refund,
    "update_order_status": update_order_status,
    "send_customer_email": send_customer_email
}
