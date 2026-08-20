"""
ArmorRefund IQ — Main CLI Entrypoint & Runner
"""

import sys
import os
import argparse
import uvicorn

sys.path.insert(0, os.path.dirname(__file__))
from database.db import init_db

def main():
    parser = argparse.ArgumentParser(description="ArmorRefund IQ — Autonomous Agent with ArmorIQ Intent Governance")
    parser.add_argument("--test", action="store_true", help="Run automated test suite")
    parser.add_argument("--reset-db", action="store_true", help="Reset and seed database")
    parser.add_argument("--port", type=int, default=8000, help="Web server port (default: 8000)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Web server host (default: 127.0.0.1)")

    args = parser.parse_args()

    if args.reset_db:
        print("[+] Resetting and re-seeding SQLite ledger database...")
        init_db(reset=True)
        print("[✓] Database initialized at armoriq_ledger.db")
        return

    if args.test:
        from test_agent import run_tests
        run_tests()
        return

    # Default: Start Web Server
    print("=" * 65)
    print("  ARMORREFUND IQ — AUTONOMOUS AI AGENT & INTENT FIREWALL")
    print(f"  Live SOC Dashboard: http://{args.host}:{args.port}")
    print("=" * 65)
    
    init_db(reset=False)
    uvicorn.run("server:app", host=args.host, port=args.port, reload=False)

if __name__ == "__main__":
    main()
