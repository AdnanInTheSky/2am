import os
import uuid
import requests
from flask import Flask, request, jsonify, render_template, redirect
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()

# =========================
# CONFIG
# =========================
MONGO_URI  = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MERCHANT_ID = os.getenv("MERCHANT_ID")
PASSWORD    = os.getenv("PAYSTATION_PASSWORD")
BASE_URL    = os.getenv("BASE_URL", "http://localhost:5000")

PAY_URL    = "https://sandbox.paystation.com.bd/initiate-payment"
STATUS_URL = "https://sandbox.paystation.com.bd/transaction-status"

app = Flask(__name__, template_folder="../templates", static_folder="../static")

# =========================
# DB
# =========================
client = MongoClient(MONGO_URI)
db     = client["paystation_demo"]
orders = db["orders"]

# =========================
# PRODUCTS (server-side truth)
# Keys: p1, p2, p3 ...
# =========================
PRODUCTS = {
    "p1": {"name": "Wireless Earbuds", "price": 5,  "emoji": "🎧", "description": "High-quality wireless earbuds for immersive audio experience.", "image": "earbuds.jpg"},
    "p2": {"name": "Phone Case",       "price": 3,  "emoji": "📱", "description": "Durable phone case for protection.",                            "image": "phone-case.jpg"},
    "p3": {"name": "USB-C Cable",      "price": 18, "emoji": "🔌", "description": "Fast-charging USB-C cable.",                                    "image": "usb-cable.jpg"},
}

# =========================
# PRODUCTS2 (bulk packs)
# Stored with prefix "b" so keys never collide with PRODUCTS.
# e.g. p1 → stored as b_p1 in the DB and cart.
# =========================
PRODUCTS2 = {
    "p1": {"name": "Chicken 5KG",  "price": 5,  "emoji": "🍗", "description": "Fresh chicken, 5KG pack.",  "image": "chicken-5kg.jpg"},
    "p2": {"name": "Chicken 10KG", "price": 3,  "emoji": "🍗", "description": "Fresh chicken, 10KG pack.", "image": "chicken-1kg.jpg"},
    "p3": {"name": "Chicken 15KG", "price": 18, "emoji": "🍗", "description": "Fresh chicken, 15KG pack.", "image": "chicken-5kg.jpg"},
}

# Merged lookup used by calc() — keys are "p1/p2/..." and "bp1/bp2/..."
ALL_PRODUCTS = {**PRODUCTS, **{f"b{k}": v for k, v in PRODUCTS2.items()}}

# =========================
# PRICE ENGINE (server-side — never trust the client)
# =========================
def calc(items):
    total      = 0
    line_items = []

    for i in items:
        pid = i.get("id")
        qty = int(i.get("qty", 1))

        if pid not in ALL_PRODUCTS or qty < 1 or qty > 10:
            raise ValueError(f"Invalid product or quantity: {pid}")

        product  = ALL_PRODUCTS[pid]
        subtotal = product["price"] * qty
        total   += subtotal
        line_items.append({
            "id":       pid,
            "name":     product["name"],
            "price":    product["price"],
            "qty":      qty,
            "subtotal": subtotal
        })

    if total <= 0:
        raise ValueError("Cart is empty")

    return total, line_items


# =========================
# ROUTES
# =========================

@app.route("/")
def home():
    # Pass both product dicts to the template.
    # The template prefixes products2 keys with "b" itself ({% set spid = "b" + pid %})
    # so they match the ALL_PRODUCTS lookup on the server.
    return render_template("index.html", products=PRODUCTS, products2=PRODUCTS2)


@app.route("/success")
def success():
    invoice = request.args.get("invoice_number", "")
    status  = request.args.get("status", "")
    return render_template("result.html", success=True, invoice=invoice, status=status)


@app.route("/failed")
def failed():
    invoice = request.args.get("invoice_number", "")
    return render_template("result.html", success=False, invoice=invoice, status="Failed")


# =========================
# API: PLACE ORDER (store only — no payment gateway)
# =========================
@app.route("/api/place-order", methods=["POST"])
def place_order():
    try:
        data = request.get_json(force=True)

        name    = str(data.get("name",    "")).strip()
        email   = "urboressentials@gmail.com"
        phone   = str(data.get("phone",   "")).strip()
        address = str(data.get("address", "")).strip()
        items   = data.get("items", [])

        if not all([name, phone, address]):
            return jsonify({"error": "All customer fields are required"}), 400

        if not items:
            return jsonify({"error": "Cart is empty"}), 400

        # Server-side price calculation
        amount, line_items = calc(items)

        invoice = str(uuid.uuid4())

        order_doc = {
            "invoice":  invoice,
            "items":    line_items,
            "amount":   amount,
            "status":   "placed",
            "verified": False,
            "payment":  "cash_on_delivery",
            "customer": {
                "name":    name,
                "email":   email,
                "phone":   phone,
                "address": address
            }
        }
        orders.insert_one(order_doc)

        return jsonify({"invoice": invoice, "amount": amount, "status": "placed"})

    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception:
        return jsonify({"error": "Server error"}), 500



@app.route("/api/create-order", methods=["POST"])
def create_order():
    try:
        data = request.get_json(force=True)

        name    = str(data.get("name",    "")).strip()
        email   = "Urboressential@gmail.com"
        phone   = str(data.get("phone",   "")).strip()
        address = str(data.get("address", "")).strip()
        items   = data.get("items", [])

        if not all([name, phone, address]):
            return jsonify({"error": "All customer fields are required"}), 400

        if not items:
            return jsonify({"error": "Cart is empty"}), 400

        # Server-side price calculation (uses ALL_PRODUCTS)
        amount, line_items = calc(items)

        invoice = str(uuid.uuid4())

        order_doc = {
            "invoice":  invoice,
            "items":    line_items,
            "amount":   amount,
            "status":   "initiated",
            "verified": False,
            "customer": {
                "name":    name,
                "email":   email,
                "phone":   phone,
                "address": address
            }
        }
        orders.insert_one(order_doc)

        # Call PayStation
        payload = {
            "merchantId":      MERCHANT_ID,
            "password":        PASSWORD,
            "invoice_number":  invoice,
            "currency":        "BDT",
            "payment_amount":  amount,
            "cust_name":       name,
            "cust_phone":      phone,
            "cust_email":      email,
            "cust_address":    address,
            "callback_url":    f"{BASE_URL}/api/payment-callback",
            "checkout_items":  str([i["name"] for i in line_items])
        }

        ps_res = requests.post(PAY_URL, data=payload, timeout=10).json()

        if ps_res.get("status") == "success" and ps_res.get("payment_url"):
            return jsonify({"payment_url": ps_res["payment_url"], "invoice": invoice})
        else:
            orders.update_one({"invoice": invoice}, {"$set": {"status": "failed"}})
            return jsonify({"error": ps_res.get("message", "Payment initiation failed")}), 400

    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception:
        return jsonify({"error": "Server error"}), 500


# =========================
# API: PAYMENT CALLBACK
# =========================
@app.route("/api/payment-callback")
def callback():
    invoice = request.args.get("invoice_number", "").strip()

    if not invoice:
        return "bad request", 400

    orders.update_one({"invoice": invoice}, {"$set": {"status": "verifying"}})

    verified_status = verify_with_paystation(invoice)

    if verified_status in ("success", "successful"):
        orders.update_one({"invoice": invoice}, {"$set": {"status": "success", "verified": True}})
        return redirect(f"/success?invoice_number={invoice}&status=Success")
    else:
        orders.update_one({"invoice": invoice}, {"$set": {"status": verified_status, "verified": True}})
        return redirect(f"/failed?invoice_number={invoice}")


def verify_with_paystation(invoice):
    """Always verify server-side — never trust client-supplied status."""
    try:
        r = requests.post(
            STATUS_URL,
            headers={"merchantId": MERCHANT_ID},
            data={"invoice_number": invoice},
            timeout=10
        ).json()
        return r.get("data", {}).get("trx_status", "failed")
    except Exception:
        return "failed"


# =========================
# API: ORDER STATUS (frontend polling)
# =========================
@app.route("/api/order-status/<invoice>")
def order_status(invoice):
    order = orders.find_one({"invoice": invoice}, {"_id": 0})
    if not order:
        return jsonify({"error": "Not found"}), 404
    return jsonify({
        "status":   order.get("status"),
        "verified": order.get("verified"),
        "amount":   order.get("amount"),
        "customer": order.get("customer", {}).get("name")
    })



# =========================
# RUN
# =========================
if __name__ == "__main__":
    app.run(debug=True)