import asyncio, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from graph_common import *

ALIASES = {
    "3M": ["MMM", "3M Company"],
    "AES Corporation": ["AES"],
    "AMD": ["Advanced Micro Devices"],
    "Activision Blizzard": ["Activision", "ATVI"],
    "Adobe": ["ADBE", "Adobe Inc"],
    "Amazon": ["AMZN", "Amazon.com"],
    "Amcor": ["AMCR"],
    "American Express": ["AMEX", "AmEx", "AXP"],
    "American Water Works": ["AWK", "American Water"],
    "Best Buy": ["BBY"],
    "Block": ["Square", "SQ"],
    "Boeing": ["BA", "Boeing Company"],
    "CVS Health": ["CVS"],
    "Coca-Cola": ["Coca Cola", "Coke"],
    "Corning": ["GLW"],
    "Costco": ["Costco Wholesale"],
    "Foot Locker": ["FL"],
    "General Mills": ["GIS"],
    "JPMorgan": ["JPM", "JP Morgan", "JPMorgan Chase"],
    "Johnson & Johnson": ["J&J", "JNJ", "Johnson and Johnson"],
    "Kraft Heinz": ["KHC", "Kraft-Heinz"],
    "Lockheed Martin": ["LMT", "Lockheed"],
    "MGM Resorts": ["MGM", "MGM Resorts International"],
    "Microsoft": ["MSFT"],
    "Netflix": ["NFLX"],
    "Nike": ["NKE"],
    "Paypal": ["PYPL", "PayPal"],
    "PepsiCo": ["PEP", "Pepsi"],
    "Pfizer": ["PFE"],
    "Ulta Beauty": ["ULTA", "Ulta"],
    "Verizon": ["VZ"],
    "Walmart": ["WMT", "Wal-Mart"],
}

async def main():
    async with open_graph(make_store("hydradb")) as g:
        ents = [{"id": company_id(c), "type": "Company", "name": c, "aliases": al} for c, al in ALIASES.items()]
        for i in range(0, len(ents), 100):
            await g.insert.facts({"entities": ents[i:i+100], "relations": []}, source_id=f"aliases-{i}")
        n = 0
        async for e in g.entities.iterate(type="Company"):
            if e.aliases: n += 1
        print("companies with aliases:", n)

if __name__ == "__main__":
    asyncio.run(main())
