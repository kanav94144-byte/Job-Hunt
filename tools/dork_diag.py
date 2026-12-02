"""One-off: run the real discovery code from GitHub's servers, then read what it found."""
import json, sys
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import dorks, sources as src
from scraper.core import in_scope_location

root = Path(__file__).resolve().parent.parent
cfg = yaml.safe_load((root / "config/companies.yml").read_text())["ats_dorks"]
profile = yaml.safe_load((root / "config/profile.yml").read_text())
cfg["max_queries_per_run"] = 24
new, state, h = dorks.discover(cfg, {}, set(), [], src.days_ago(0))
print("HEALTH", json.dumps({k: v for k, v in h.items() if k != "added"}), flush=True)
print("NEW", len(new), flush=True)
for c in new[:40]:
    ats = c["ats"]
    try:
        jobs = src.ATS[ats["type"]][0](ats)
        india = [j for j in jobs if in_scope_location(j.location, profile)]
        print(f"CO {c['name']} ({ats['type']}:{ats['tenant']}) hits={c['hits']} roles={len(jobs)} india={len(india)} e.g. {[j.title for j in india[:3]]}", flush=True)
    except Exception as e:
        print(f"CO {c['name']} ({ats['type']}:{ats['tenant']}) READ FAILED {type(e).__name__}: {str(e)[:80]}", flush=True)
