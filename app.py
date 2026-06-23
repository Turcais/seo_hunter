# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı SEO Denetim · birleşik Flask sunucu
  /                 → arayüz
  POST /api/analyze → tek sayfa (+PSI) · geçmişe kaydeder
  GET  /api/crawl   → tüm-site (SSE canlı akış)
  POST /api/ai      → AI içerik analizi + kopyala-yapıştır düzeltme paketi
  POST /api/compare → iki sayfa rakip karşılaştırması
  GET  /api/history → URL skor trendi
Çalıştır:  python app.py   →  http://127.0.0.1:5000
"""
import json
from flask import Flask, render_template, request, jsonify, Response, stream_with_context

from seo_analyzer import analyze
from pagespeed import fetch_pagespeed
from crawler import SiteCrawler
from ai_analyst import analyze_with_ai, build_fix_kit, extract_page_data
from compare import build_compare
import history

app = Flask(__name__)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    keyword = (data.get("keyword") or "").strip() or None
    if not url:
        return jsonify({"ok": False, "error": "URL girilmedi."}), 400
    try:
        result = analyze(url, keyword)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Analiz hatası: {e}"}), 500

    if result.get("ok"):
        history.save_scan(result["meta"]["final_url"], keyword,
                          result["score"], result["summary"])
        result["history"] = history.get_history(result["meta"]["final_url"])
        if data.get("psi"):
            result["pagespeed"] = fetch_pagespeed(
                result["meta"]["final_url"],
                api_key=(data.get("psi_key") or "").strip() or None,
                strategy=data.get("psi_strategy") or "mobile")
    return jsonify(result)


@app.route("/api/crawl")
def api_crawl():
    url = (request.args.get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "error": "URL girilmedi."}), 400
    crawler = SiteCrawler(
        url, keyword=request.args.get("keyword") or None,
        max_pages=request.args.get("max_pages", 40),
        max_depth=request.args.get("max_depth", 3),
        check_links=request.args.get("check_links", "1") != "0",
        delay=float(request.args.get("delay", 0.25)))

    @stream_with_context
    def gen():
        try:
            for ev in crawler.crawl():
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type':'error','error':str(e)})}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/ai", methods=["POST"])
def api_ai():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    keyword = (data.get("keyword") or "").strip() or None
    if not url:
        return jsonify({"ok": False, "error": "URL girilmedi."}), 400
    try:
        page = extract_page_data(url, keyword)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Sayfa alınamadı: {e}"}), 500

    ai = analyze_with_ai(
        page,
        provider=data.get("provider", "ollama"),
        model=(data.get("model") or "").strip() or None,
        api_key=(data.get("api_key") or "").strip() or None,
        base_url=(data.get("base_url") or "").strip() or None)

    report = None
    try:
        report = analyze(url, keyword)
    except Exception:
        pass
    fix_kit = build_fix_kit(report or {"checks": [], "meta": {"final_url": page["url"]}}, ai)
    return jsonify({"ok": ai.get("ok", False), "ai": ai, "fix_kit": fix_kit,
                    "error": ai.get("error")})


@app.route("/api/compare", methods=["POST"])
def api_compare():
    data = request.get_json(silent=True) or {}
    ua, ub = (data.get("url_a") or "").strip(), (data.get("url_b") or "").strip()
    kw = (data.get("keyword") or "").strip() or None
    if not ua or not ub:
        return jsonify({"ok": False, "error": "İki URL de gerekli."}), 400
    try:
        ra, rb = analyze(ua, kw), analyze(ub, kw)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Analiz hatası: {e}"}), 500
    if not ra.get("ok"):
        return jsonify({"ok": False, "error": "A sayfası alınamadı: " + ra.get("error", "")}), 502
    if not rb.get("ok"):
        return jsonify({"ok": False, "error": "B sayfası alınamadı: " + rb.get("error", "")}), 502
    return jsonify(build_compare(ra, rb))


@app.route("/api/history")
def api_history():
    url = (request.args.get("url") or "").strip()
    if not url:
        return jsonify(history.recent_urls())
    return jsonify(history.get_history(url))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True, threaded=True)
