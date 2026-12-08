"""Synthetic demo environment: customers, merchants, contacts, behavioural history. Entirely fictional."""
from __future__ import annotations

import hashlib
import random
import uuid
from datetime import datetime, timedelta, timezone

from payguard import adapters, db
from payguard.features import engineer

DEMO_PIN = "1234"
HANDLE = "payguard"

# id, name, city, balance, typical amount, kyc, per_txn_limit, daily_limit, category
CUSTOMERS = [
    ("C100100001", "Aarav Mehta", "Bengaluru", 84250, 600, "VERIFIED", 100000, 200000, "Software engineer"),
    ("C100100002", "Priya Nair", "Kochi", 126400, 1400, "VERIFIED", 100000, 200000, "Doctor"),
    ("C100100003", "Rohan Iyer", "Chennai", 52300, 450, "VERIFIED", 100000, 200000, "Graduate student"),
    ("C100100004", "Ananya Sharma", "New Delhi", 98750, 2200, "VERIFIED", 100000, 200000, "Architect"),
    ("C100100005", "Vikram Singh", "Jaipur", 143000, 3500, "VERIFIED", 150000, 300000, "Business owner"),
    ("C100100006", "Meera Krishnan", "Hyderabad", 38900, 380, "VERIFIED", 100000, 200000, "Teacher"),
    ("C100100007", "Kabir Desai", "Mumbai", 71200, 900, "VERIFIED", 100000, 200000, "Designer"),
    ("C100100008", "Sana Qureshi", "Pune", 61800, 700, "PENDING_RE_KYC", 25000, 50000, "Freelancer (re-KYC pending)"),
]
MERCHANTS = [
    ("M100100001", "Chai Point Café", "Beverages"), ("M100100002", "FreshBasket Grocers", "Groceries"),
    ("M100100003", "MetroCab Rides", "Transport"), ("M100100004", "StreamBox Subscriptions", "Entertainment"),
    ("M100100005", "City Pharmacy Plus", "Healthcare"), ("M100100006", "Volt Power Utility", "Utilities"),
]
EXTERNAL_DEMO_VPAS = [("riya.kapoor@oknpci", "Riya Kapoor"), ("dev.malhotra@sbinpci", "Dev Malhotra"), ("quickloans.pay@fastpay", "QuickLoans Pay")]
ANALYSTS = [{"id": "riya", "name": "Riya Kapoor", "role": "L2 Fraud Analyst"}, {"id": "dev", "name": "Dev Malhotra", "role": "L1 Fraud Analyst"},
            {"id": "neha", "name": "Neha Rao", "role": "Fraud Operations Lead"}]
SEEDED_ANALYST_NAMES = [a["name"] for a in ANALYSTS]


def vpa_for(name: str) -> str:
    return f"{name.lower().replace(' ', '.').replace('é', 'e')}@{HANDLE}"


def hash_pin(pin: str) -> str:
    return hashlib.sha256(f"payguard-demo:{pin}".encode()).hexdigest()


def clear_all(include_audit: bool) -> None:
    with db.tx() as c:
        for t in db.DATA_TABLES:
            c.execute(f"DELETE FROM {t}")
        if include_audit:
            db.set_meta(c, "allow_audit_purge", "1")
            c.execute("DELETE FROM audit")
            db.set_meta(c, "allow_audit_purge", "0")


def load_environment(seed: int = 42, label: str = "demo") -> str:
    """(Re)create accounts + behavioural history. Caller should have cleared data first."""
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    # run IDs are unique per run (never derived from the seed); the seed is stored alongside for reproducibility
    run_id = f"RUN-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:5].upper()}"
    epoch = now - timedelta(days=30)
    with db.tx() as c:
        db.set_meta(c, "run_id", run_id); db.set_meta(c, "seed", str(seed)); db.set_meta(c, "epoch", epoch.isoformat())
        c.execute("INSERT INTO runs(run_id,started_at,seed,label) VALUES (?,?,?,?)", (run_id, db.utcnow(), seed, label))
        adapters.seed_adapters(c)
        created = db.utcnow()
        for cid, name, city, bal, typ, kyc, ptl, dl, cat in CUSTOMERS:
            c.execute("INSERT INTO accounts(account_id,kind,name,upi_id,phone,bank,city,kyc_status,balance,held,per_txn_limit,daily_limit,pin,category,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, "customer", name, vpa_for(name), f"+91 9{rng.randrange(10**8, 10**9)}", "PAYGUARD Bank (simulated)", city, kyc, bal, 0, ptl, dl, hash_pin(DEMO_PIN), cat, created))
        for mid, name, cat in MERCHANTS:
            c.execute("INSERT INTO accounts(account_id,kind,name,upi_id,bank,city,kyc_status,balance,held,per_txn_limit,daily_limit,category,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (mid, "merchant", name, f"{name.lower().replace(' ', '').replace('é', 'e')}@{HANDLE}", "PAYGUARD Bank (simulated)", "—", "VERIFIED", 0, 0, 10**9, 10**9, cat, created))
        custs = [x[0] for x in CUSTOMERS]
        for cid in custs:
            others = [o for o in custs if o != cid]
            rng.shuffle(others)
            for i, o in enumerate(others[:3]):
                c.execute("INSERT INTO contacts VALUES (?,?,?,?)", (cid, o, None, 1 if i < 2 else 0))
            for m in rng.sample([m[0] for m in MERCHANTS], 3):
                c.execute("INSERT INTO contacts VALUES (?,?,?,?)", (cid, m, None, 0))
            for dev, ip in (("Pixel 8 · Android 15", "49.37.xx.xx"), ("iPhone 15 · iOS 18", "106.51.xx.xx"), ("Chrome · Windows 11", "103.21.xx.xx")):
                days = rng.randint(0, 9)
                c.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", (db.new_id("SES"), cid, (now - timedelta(days=days, hours=rng.randint(0, 20))).isoformat(timespec="milliseconds"), dev, ip, "India (synthetic)", "ENDED"))
            c.execute("INSERT INTO notifications(account_id,ts,channel,title,body,status,kind) VALUES (?,?,?,?,?,?,?)",
                      (cid, db.utcnow(), "PUSH (simulated)", "Welcome to PAYGUARD Pay", "Your demo account is ready. All data here is synthetic.", "SENT", "INFO"))
        _seed_history(c, rng, now, epoch)
        db.audit(c, "DEMO_ENVIRONMENT_LOADED", actor="demo-control", entity_type="run", entity_id=run_id, run_id=run_id, detail={"seed": seed, "accounts": len(CUSTOMERS) + len(MERCHANTS)})
    return run_id


def _seed_history(c, rng: random.Random, now: datetime, epoch: datetime, per_customer: int = 26) -> None:
    accounts = {r["account_id"]: dict(r) for r in c.execute("SELECT * FROM accounts").fetchall()}
    contacts: dict[str, list[str]] = {}
    for r in c.execute("SELECT owner_id, contact_id FROM contacts").fetchall():
        contacts.setdefault(r["owner_id"], []).append(r["contact_id"])
    specs = []
    for (cid, _n, _c, bal, typ, *_r) in CUSTOMERS:
        payees = contacts[cid]
        for _ in range(per_customer):
            to = rng.choice(payees)
            merchant = accounts[to]["kind"] == "merchant"
            amt = round(max(20.0, rng.lognormvariate(0, 0.45) * typ * (1.0 if merchant else 1.6)) / 5) * 5
            ts = now - timedelta(days=rng.uniform(0.5, 27), hours=0)
            ts = ts.replace(hour=rng.randint(8, 21), minute=rng.randint(0, 59), second=rng.randint(0, 59), microsecond=0)
            if ts >= now - timedelta(hours=6):
                ts -= timedelta(days=1)
            specs.append({"sender": cid, "to": to, "amount": float(amt), "ts": ts})
    # derive consistent balances walking backwards from each sender's current balance
    by_sender: dict[str, list[dict]] = {}
    for s in specs:
        by_sender.setdefault(s["sender"], []).append(s)
    for cid, lst in by_sender.items():
        tracker = accounts[cid]["balance"]
        for s in sorted(lst, key=lambda x: x["ts"], reverse=True):
            s["new_org"], s["old_org"] = tracker, tracker + s["amount"]
            tracker = s["old_org"]
    for s in sorted(specs, key=lambda x: x["ts"]):
        to = accounts[s["to"]]
        merchant = to["kind"] == "merchant"
        ptype = "PAYMENT" if merchant else "TRANSFER"
        old_d = 0.0 if merchant else float(to["balance"])
        new_d = 0.0 if merchant else old_d + s["amount"]
        txn_id = db.new_id("TXN")
        created = s["ts"].isoformat(timespec="milliseconds")
        step = (s["ts"] - epoch).total_seconds() / 3600
        f, sig, _seq = engineer(c, txn_id=txn_id, created_at=created, sender_id=s["sender"], receiver_id=s["to"], amount=s["amount"], step=step, ptype=ptype,
                                old_org=s["old_org"], new_org=s["new_org"], old_dest=old_d, new_dest=new_d)
        c.execute(
            "INSERT INTO transactions(txn_id,correlation_id,run_id,sender_id,receiver_id,receiver_vpa,receiver_name,external,amount,note,txn_type,channel,source,created_at,step,status,outcome,decision,decision_source,"
            "customer_message,features_json,signals_json,settlement_status,hold_state,authorised,settled_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,'SETTLED','SUCCESSFUL','HISTORICAL','SEED','Historical payment (seed data, not model-scored)',?,?,'SETTLED','NONE',1,?,?)",
            (txn_id, db.new_id("COR"), db.get_meta("run_id", c), s["sender"], s["to"], to["upi_id"], to["name"], s["amount"], None,
             ptype, "MERCHANT" if merchant else "P2P", "seed", created, step, db.jdump(f), db.jdump(sig), created, created))
