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
cfg["max_queries_per_run"] = 40
new, state, h = dorks.discover(cfg, {}, set(), [], src.days_ago(0))
print("HEALTH", json.dumps({k: v for k, v in h.items() if k != "added"}), flush=True)
print("NEW", len(new), flush=True)
from scraper.core import Evaluator
from scraper.run import LOCATION_FILTERED_ATS
import re
ev = Evaluator(profile)
from scraper.run import NOT_A_COMPANY
vet_ex = re.compile(re.sub(r'\s*\|\s*', '|', cfg['vet_exclude_pattern'].strip()), re.I)
vet_rx = re.compile(re.sub(r'\s*\|\s*', '|', cfg['vet_title_pattern'].strip()), re.I)
kept = 0
for c in [c for c in new if not NOT_A_COMPANY.search(c['name'])]:
    ats = c["ats"]
    try:
        js = src.ATS[ats["type"]][0](ats)
        if ats["type"] in LOCATION_FILTERED_ATS:
            js = [j for j in js if in_scope_location(j.location, profile)]
        good = [j.title for j in js if ev.title_ok(j.title) and vet_rx.search(j.title or "") and not vet_ex.search(j.title or "")]
    except Exception as e:
        print(f"CO {c['name']} UNREADABLE {type(e).__name__}", flush=True); continue
    kept += bool(good)
    print(f"CO {'KEEP' if good else 'drop'} {c['name']} ({ats['type']}:{ats['tenant']}) matching={len(good)} e.g. {good[:3]}", flush=True)
print("KEPT", kept, "of", len(new), flush=True)
