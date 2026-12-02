"""One-off: which search backends / query shapes return results from GitHub's servers?"""
import time
from ddgs import DDGS

QUERIES = {
    "simple": 'site:jobs.lever.co strategy manager bangalore',
    "one_role_one_city": 'site:jobs.lever.co "Strategy Manager" "Bangalore"',
    "short_or": 'site:jobs.lever.co ("Strategy Manager" OR "Chief of Staff") ("Bangalore" OR "Bengaluru")',
    "full": 'site:jobs.lever.co ("Strategy Manager" OR "Corporate Strategy" OR "Strategy & Operations" OR "Strategy Associate" OR "Business Strategy") ("Bangalore" OR "Bengaluru")',
}
for backend in ["auto", "duckduckgo", "bing", "brave", "google", "yahoo", "mojeek", "yandex"]:
    for name, q in QUERIES.items():
        for tl in (None, "w"):
            try:
                r = DDGS().text(q, region="in-en", timelimit=tl, max_results=20, backend=backend)
                urls = [x.get("href", "") for x in r]
                print(f"{backend:10} {name:18} tl={tl or '-':2} -> {len(r):2} results; ats={sum('lever.co' in u for u in urls)}", flush=True)
            except Exception as e:
                print(f"{backend:10} {name:18} tl={tl or '-':2} -> ERR {type(e).__name__}: {str(e)[:110]}", flush=True)
            time.sleep(2)
