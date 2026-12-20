"""Writes samples/store_sales_example.csv: a made-up, deliberately messy export (₹ amounts with Indian commas,
day-first dates, a blank line and a Grand Total row), for trying the upload. Fixed seed, so it is the same every time."""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

rng = random.Random(7)
stores = ["Pune - FC Road", "Pune - Hinjewadi", "Nashik", "Nagpur", "Kolhapur"]
items = {"Mobiles": [("Redmi 13C", 8999), ("Galaxy M15", 12999), ("Nord CE4", 24999)],
         "Accessories": [("Earbuds", 1499), ("Charger 33W", 899), ("Phone Cover", 299)],
         "Laptops": [("IdeaPad Slim 3", 38990), ("Vivobook 15", 42990)]}
out = Path(__file__).with_name("store_sales_example.csv")
total = 0.0
with out.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["Invoice No", "Invoice Date", "Store", "Item", "Category", "Qty", "Rate", "Amount", "Payment Mode"])
    d, n = date(2024, 4, 1), 1
    while d <= date(2025, 3, 31):
        festive = 1.8 if d.month in (10, 11) else 1.0
        for _ in range(int(rng.gauss(4, 1.2) * festive)):
            cat = rng.choices(list(items), [0.45, 0.4, 0.15])[0]
            item, price = rng.choice(items[cat])
            qty = rng.choices([1, 2, 3], [0.8, 0.15, 0.05])[0]
            amount = qty * price
            total += amount
            amt_text = f"₹{amount:,.2f}" if rng.random() < 0.7 else str(amount)
            w.writerow([f"INV-{n:05d}", d.strftime("%d/%m/%Y"), rng.choices(stores, [0.3, 0.22, 0.18, 0.18, 0.12])[0], item, cat,
                        qty, price, amt_text, rng.choice(["UPI", "UPI", "Cash", "Card"])])
            n += 1
        if d == date(2024, 9, 15):
            w.writerow([])
        d += timedelta(days=1)
    w.writerow(["Grand Total", "", "", "", "", "", "", f"₹{total:,.2f}", ""])
print(f"Wrote {out} ({n - 1} invoices)")
