# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · PageSpeed Insights / Lighthouse modülü
Google PageSpeed Insights v5 API'sini çağırır; lab skorları, Core Web Vitals
(hem lab hem CrUX saha verisi) ve en yüksek kazanç fırsatlarını çıkarır.

API anahtarı opsiyonel (anahtarsız da çalışır ama düşük kota).
Anahtar al: https://developers.google.com/speed/docs/insights/v5/get-started
"""
import requests

PSI_ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

# Saha (CrUX) metrik anahtarları → okunur ad
FIELD_METRICS = {
    "LARGEST_CONTENTFUL_PAINT_MS": ("LCP", "ms"),
    "CUMULATIVE_LAYOUT_SHIFT_SCORE": ("CLS", ""),
    "INTERACTION_TO_NEXT_PAINT": ("INP", "ms"),
    "FIRST_CONTENTFUL_PAINT_MS": ("FCP", "ms"),
    "EXPERIMENTAL_TIME_TO_FIRST_BYTE": ("TTFB", "ms"),
}

# Lab (Lighthouse) metrik audit id → okunur ad
LAB_METRICS = {
    "largest-contentful-paint": "LCP",
    "cumulative-layout-shift": "CLS",
    "total-blocking-time": "TBT",
    "first-contentful-paint": "FCP",
    "speed-index": "Speed Index",
    "interactive": "TTI",
}

CAT_TR = {
    "performance": "Performans",
    "accessibility": "Erişilebilirlik",
    "best-practices": "En İyi Uygulamalar",
    "seo": "SEO",
}


def fetch_pagespeed(url, api_key=None, strategy="mobile", timeout=70):
    """PSI'yi çağırır ve parse edilmiş sonuç döndürür."""
    params = {
        "url": url,
        "strategy": strategy,
        "category": ["performance", "accessibility", "best-practices", "seo"],
    }
    if api_key:
        params["key"] = api_key
    try:
        r = requests.get(PSI_ENDPOINT, params=params, timeout=timeout)
        if r.status_code != 200:
            return {"ok": False,
                    "error": f"PSI HTTP {r.status_code}: {_short_err(r)}"}
        return parse_pagespeed(r.json(), strategy)
    except requests.exceptions.Timeout:
        return {"ok": False, "error": "PageSpeed API zaman aşımına uğradı (büyük sayfa olabilir)."}
    except Exception as e:
        return {"ok": False, "error": f"PageSpeed API hatası: {e}"}


def _short_err(resp):
    try:
        return resp.json().get("error", {}).get("message", "")[:160]
    except Exception:
        return resp.text[:160]


def parse_pagespeed(data, strategy="mobile"):
    """Ham PSI JSON'unu kompakt rapora indirger (test edilebilir saf fonksiyon)."""
    lh = data.get("lighthouseResult", {})
    if not lh:
        return {"ok": False, "error": "PSI yanıtında lighthouseResult yok."}

    # --- kategori skorları ---
    scores = {}
    for key, cat in lh.get("categories", {}).items():
        sc = cat.get("score")
        scores[key] = {
            "label": CAT_TR.get(key, key),
            "score": round(sc * 100) if sc is not None else None,
        }

    audits = lh.get("audits", {})

    # --- lab metrikleri ---
    lab = []
    for aid, name in LAB_METRICS.items():
        a = audits.get(aid)
        if a and a.get("displayValue"):
            lab.append({
                "name": name,
                "value": a.get("displayValue"),
                "score": _to100(a.get("score")),
            })

    # --- saha (CrUX) metrikleri ---
    field = []
    le = data.get("loadingExperience", {}) or {}
    for mkey, m in (le.get("metrics", {}) or {}).items():
        if mkey in FIELD_METRICS:
            name, unit = FIELD_METRICS[mkey]
            pct = m.get("percentile")
            val = _fmt_field(name, pct)
            field.append({
                "name": name,
                "value": val,
                "category": m.get("category", ""),   # FAST / AVERAGE / SLOW
            })
    field_overall = le.get("overall_category")   # genel CrUX değerlendirmesi

    # --- fırsatlar (kazanç süresi olan auditler) ---
    opps = []
    for aid, a in audits.items():
        det = a.get("details", {})
        if det.get("type") == "opportunity":
            saving = (det.get("overallSavingsMs")
                      or a.get("numericValue") or 0)
            if saving and saving > 50:
                opps.append({
                    "title": a.get("title", aid),
                    "desc": _clean(a.get("description", "")),
                    "savings_ms": round(saving),
                    "score": _to100(a.get("score")),
                })
    opps.sort(key=lambda o: o["savings_ms"], reverse=True)

    # --- başarısız teşhisler (skoru düşük binary auditler) ---
    diagnostics = []
    for aid, a in audits.items():
        if a.get("score") is not None and a["score"] < 0.9 \
                and a.get("scoreDisplayMode") in ("binary", "metricSavings", "numeric") \
                and aid not in LAB_METRICS and a.get("details", {}).get("type") != "opportunity":
            diagnostics.append({
                "title": a.get("title", aid),
                "desc": _clean(a.get("description", "")),
                "score": _to100(a.get("score")),
            })
    diagnostics.sort(key=lambda d: d["score"] if d["score"] is not None else 100)

    return {
        "ok": True,
        "strategy": strategy,
        "scores": scores,
        "lab_metrics": lab,
        "field_metrics": field,
        "field_overall": field_overall,
        "opportunities": opps[:8],
        "diagnostics": diagnostics[:8],
    }


def _to100(s):
    return round(s * 100) if isinstance(s, (int, float)) else None


def _fmt_field(name, pct):
    if pct is None:
        return "-"
    if name == "CLS":
        return str(round(pct / 100, 3))
    if pct >= 1000:
        return f"{round(pct/1000, 2)} s"
    return f"{pct} ms"


def _clean(txt):
    # Lighthouse açıklamalarındaki markdown link/sentaksı sadeleştir
    import re
    txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
    return txt.strip()[:240]


if __name__ == "__main__":
    import json
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://github.com"
    print(json.dumps(fetch_pagespeed(u), ensure_ascii=False, indent=2))
