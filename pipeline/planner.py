"""Stage 5a: prerequisite-aware plan generation with evaluation criteria (rule + scoring based, fully explainable)."""
import heapq
from .common import RULES_VERSION, now


def _satisfied(mod, proj):
    return all(proj.get(s, 0) >= lvl for s, lvl in mod["skills"].items())


def _target_module(skill, have, need, modules):
    cands = [m for m in modules if m["skills"].get(skill, 0) > have]
    full = [m for m in cands if m["skills"][skill] >= need]
    if full:
        return min(full, key=lambda m: (m["skills"][skill], m["hours"]))
    return max(cands, key=lambda m: m["skills"][skill]) if cands else None


def _closure(mod, by, proj, chosen):
    """Add `mod` and every unsatisfied prerequisite (depth first)."""
    for p in mod["prerequisites"]:
        pm = by[p]
        if p not in chosen and not _satisfied(pm, proj):
            _closure(pm, by, proj, chosen)
    chosen[mod["module_id"]] = mod
    for s, l in mod["skills"].items():
        proj[s] = max(proj.get(s, 0), l)


def generate_plan(silver, feats, lc, version=1):
    p, track = silver["parsed"], silver["track"]
    req, have = p["required"], p["skills_effective"]
    by = {m["module_id"]: m for m in lc["modules"]}
    tpl = {t["template_id"]: t for t in lc["rubric_templates"]}
    gaps = {k: v - have.get(k, 0) for k, v in req.items() if v > have.get(k, 0)}
    proj, chosen, covers = dict(have), {}, {}
    mandatory = [m for m in lc["modules"] if m["mandatory"]] if track == "onboarding" else []
    for m in mandatory:
        _closure(m, by, proj, chosen)
    for skill in sorted(gaps, key=lambda s: -(req[s] * gaps[s])):  # biggest weighted gap first
        if proj.get(skill, 0) >= req[skill]:
            continue
        t = _target_module(skill, proj.get(skill, 0), req[skill], lc["modules"])
        if t is None:
            covers.setdefault("__uncovered__", []).append(skill)
            continue
        _closure(t, by, proj, chosen)
    # which gap skills each chosen module closes
    for mid, m in chosen.items():
        covers[mid] = [s for s in m["skills"] if s in gaps]
    ev = p["evidence"]
    unsaid_skills = {s for u in p["unsaid"] for s in u["delta_skills"]}

    def relevance(m):
        return sum(req[s] * min(gaps[s], m["skills"][s] - have.get(s, 0)) for s in covers[m["module_id"]] if m["skills"][s] > have.get(s, 0)) / m["hours"]

    def prio(m):
        b = relevance(m)
        if m["mandatory"]:
            b += 1000
        if set(covers[m["module_id"]]) & unsaid_skills:
            b *= 1.5  # unsaid responsibilities bite from day one
        return b

    # topological order (Kahn) with priority tie-break
    indeg = {mid: sum(1 for q in m["prerequisites"] if q in chosen) for mid, m in chosen.items()}
    heap = [(-prio(m), mid) for mid, m in chosen.items() if indeg[mid] == 0]
    heapq.heapify(heap)
    order = []
    while heap:
        _, mid = heapq.heappop(heap); order.append(mid)
        for o, m in chosen.items():
            if mid in m["prerequisites"]:
                indeg[o] -= 1
                if indeg[o] == 0:
                    heapq.heappush(heap, (-prio(m), o))
    assert len(order) == len(chosen), "cycle in prerequisites"
    ctx = {"onboarding": f"{silver['name']} ({p['jd_title']})", "promotion": f"{silver['name']} promotion to {p['jd_title']}",
           "assignment": f"{silver['name']} PoC: {p['jd_title']}"}[track]
    mods = []
    for i, mid in enumerate(order, 1):
        m = chosen[mid]; e = m["eval"]; t = tpl[e["template_id"]]
        core = m["mandatory"] or any(req.get(s, 0) >= 3 for s in covers[mid])
        why = []
        for s in covers[mid]:
            items = sorted(ev.get(s, []), key=lambda x: {"unsaid": 0, "gap": 1, "evidence": 2}.get(x["kind"], 3))[:2]
            why.append({"skill": s, "have": have.get(s, 0), "need": req[s],
                        "evidence": [f"{x['source']} / {x['ref']}: {x['snippet']}" for x in items] or [f"Required level {req[s]} by {p['jd_title']}"]})
        if m["mandatory"]:
            why.append({"skill": "Compliance", "have": 0, "need": 2, "evidence": ["Mandatory onboarding module (DPDP / security policy)"]})
        reviewer = silver.get("manager", "Manager") if e["reviewer_role"] == "Manager" else e["reviewer"]
        mods.append({"order": i, "module_id": mid, "title": m["title"], "hours": m["hours"], "prerequisites": [q for q in m["prerequisites"] if q in chosen],
                     "priority": "must_have" if core else "nice_to_have", "relevance": round(relevance(m), 3), "closes_gaps": covers[mid], "why": why,
                     "evaluation": {"type": t["type"], "task": e["task"].format(context=ctx), "rubric_template": f"{t['template_id']} v{t['version']}",
                                    "criteria": t["criteria"], "pass_threshold": t["pass_threshold"], "reviewer": reviewer, "reviewer_role": e["reviewer_role"],
                                    "signoff": "Reviewer sign-off required; plan never auto-completes"}})
    return {"entity_id": silver["entity_id"], "name": silver["name"], "track": track, "target": p["jd_title"], "generated_at": now(),
            "rules_version": RULES_VERSION, "status": "DRAFT - pending manager approval", "modules": mods,
            "total_hours": sum(m["hours"] for m in mods), "uncovered_skills": covers.get("__uncovered__", []),
            "gaps": {k: {"have": have.get(k, 0), "need": req[k]} for k in gaps}, "fitment_score": feats["fitment_score"],
            "human_in_the_loop": "AI drafts; the reporting manager must approve. No promotion, probation or pay decision is automated."}
