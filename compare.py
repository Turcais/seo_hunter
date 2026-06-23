# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · Rakip Karşılaştırma
İki sayfanın denetim raporunu kontrol-bazında karşılaştırır; nerede önde,
nerede geride olduğunu çıkarır.
"""
RANK = {"fail": 0, "warn": 1, "info": 2, "pass": 3}


def build_compare(a, b):
    ca = {c["id"]: c for c in a.get("checks", [])}
    cb = {c["id"]: c for c in b.get("checks", [])}
    rows = []
    a_wins = b_wins = tie = 0
    for cid in (set(ca) & set(cb)):
        x, y = ca[cid], cb[cid]
        rx, ry = RANK.get(x["status"], 2), RANK.get(y["status"], 2)
        if rx > ry:
            winner, a_wins = "a", a_wins + 1
        elif ry > rx:
            winner, b_wins = "b", b_wins + 1
        else:
            winner, tie = None, tie + 1
        rows.append({"id": cid, "title": x["title"], "category": x["category"],
                     "a": x["status"], "b": y["status"],
                     "a_val": x["value"], "b_val": y["value"],
                     "winner": winner, "fix": x.get("fix", "")})
    # farklılıklar önce; kaybettiğimiz (b kazanan) en üste
    rows.sort(key=lambda r: (r["winner"] is None, r["winner"] != "b", r["category"]))
    return {
        "ok": True,
        "a": {"url": a["meta"]["final_url"], "score": a["score"], "grade": a["grade"]},
        "b": {"url": b["meta"]["final_url"], "score": b["score"], "grade": b["grade"]},
        "score_delta": a["score"] - b["score"],
        "tally": {"a_wins": a_wins, "b_wins": b_wins, "tie": tie},
        "rows": rows,
    }
