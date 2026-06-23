# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · AI Analiz Katmanı
Sayfa içeriğini bir LLM'e gönderir; arama niyeti, içerik boşlukları, E-E-A-T
değerlendirmesi ve yeniden yazılmış title/meta/FAQ önerileri çıkarır.
Ardından bunları + motor bulgularını "kopyala-yapıştır hazır" düzeltme
paketine (fix-kit) dönüştürür.

Sağlayıcılar (pluggable):
  • ollama     — yerel, ücretsiz (varsayılan):  http://localhost:11434
  • anthropic  — Claude API
  • openai     — OpenAI uyumlu (base_url ile özelleştirilebilir)
"""
import json
import re
import requests

def extract_page_data(url, keyword=None, timeout=20):
    """AI'ya gönderilecek sayfa verisini tek istekte çıkarır."""
    from bs4 import BeautifulSoup
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AvciSEOBot/1.0)"}
    r = requests.get(url if re.match(r"^https?://", url) else "https://" + url,
                     headers=headers, timeout=timeout, allow_redirects=True)
    soup = BeautifulSoup(r.text, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else ""
    md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    desc = (md.get("content") or "").strip() if md else ""
    h1 = soup.find("h1")
    headings = [h.get_text(strip=True) for h in soup.find_all(["h2", "h3"])]
    for s in soup(["script", "style", "noscript"]):
        s.decompose()
    text = soup.get_text(separator=" ", strip=True)
    return {"url": r.url, "keyword": keyword, "title": title, "description": desc,
            "h1": h1.get_text(strip=True) if h1 else "", "headings": headings,
            "text": text}


PROMPT = """Sen kıdemli bir Türk SEO ve içerik stratejistisin. Sana bir web sayfasının verileri verilecek.
Görevin bu sayfayı analiz edip İYİLEŞTİRME önerileri üretmek.

YALNIZCA geçerli JSON döndür. Markdown, açıklama, kod bloğu YOK. Türkçe yaz.

JSON şeması:
{
  "intent": "bilgilendirici | ticari | işlemsel | navigasyonel",
  "intent_note": "tek cümle gerekçe",
  "content_gaps": ["hedef kelime için eksik olan 3-6 alt başlık/konu"],
  "entities_missing": ["sayfada bahsedilmesi beklenen ama eksik 2-5 varlık/terim"],
  "eeat": {"score": 0-100 arası tam sayı, "notes": "uzmanlık/otorite/güven açısından tek cümle"},
  "title_suggestions": ["60 karakteri aşmayan, hedef kelimeli 3 alternatif başlık"],
  "meta_description": "120-160 karakter, eylem çağrılı meta açıklama",
  "faq": [{"q": "kullanıcının sorabileceği soru", "a": "kısa net cevap"}],
  "verdict": "sayfanın SEO/içerik durumu hakkında 1-2 cümle özet"
}

content_gaps ve faq, hedef kelimenin arama niyetine GERÇEKTEN hitap etmeli. Genel laf etme."""


def _build_user_msg(page):
    return (
        f"URL: {page.get('url','')}\n"
        f"Hedef kelime: {page.get('keyword') or '(belirtilmemiş)'}\n"
        f"Başlık (title): {page.get('title','')}\n"
        f"Meta açıklama: {page.get('description','')}\n"
        f"H1: {page.get('h1','')}\n"
        f"Alt başlıklar (H2/H3): {', '.join(page.get('headings', [])[:20])}\n\n"
        f"İçerik (kısaltılmış):\n{(page.get('text','') or '')[:3000]}"
    )


# ---- sağlayıcı çağrıları ---------------------------------------------------
def _call_ollama(user_msg, model, base, timeout):
    r = requests.post(f"{base.rstrip('/')}/api/chat", timeout=timeout, json={
        "model": model, "stream": False, "format": "json",
        "options": {"temperature": 0.4},
        "messages": [{"role": "system", "content": PROMPT},
                     {"role": "user", "content": user_msg}],
    })
    r.raise_for_status()
    return r.json().get("message", {}).get("content", "")


def _call_anthropic(user_msg, model, api_key, timeout):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=timeout,
                      headers={"x-api-key": api_key,
                               "anthropic-version": "2023-06-01",
                               "content-type": "application/json"},
                      json={"model": model, "max_tokens": 1500,
                            "system": PROMPT,
                            "messages": [{"role": "user", "content": user_msg}]})
    r.raise_for_status()
    blocks = r.json().get("content", [])
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def _call_openai(user_msg, model, api_key, base, timeout):
    r = requests.post(f"{base.rstrip('/')}/chat/completions", timeout=timeout,
                      headers={"Authorization": f"Bearer {api_key}",
                               "Content-Type": "application/json"},
                      json={"model": model, "temperature": 0.4,
                            "response_format": {"type": "json_object"},
                            "messages": [{"role": "system", "content": PROMPT},
                                         {"role": "user", "content": user_msg}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def parse_ai_json(raw):
    """LLM çıktısını güvenli JSON'a indirger (fence/önek temizler)."""
    if not raw:
        return None
    txt = raw.strip()
    txt = re.sub(r"^```(?:json)?|```$", "", txt, flags=re.M).strip()
    # ilk { ... son } arası
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        txt = m.group(0)
    try:
        return json.loads(txt)
    except Exception:
        return None


def analyze_with_ai(page, provider="ollama", model=None, api_key=None,
                    base_url=None, timeout=90):
    """LLM analizi döndürür: {ok, data|error, provider, model}."""
    user_msg = _build_user_msg(page)
    try:
        if provider == "ollama":
            model = model or "llama3.1"
            raw = _call_ollama(user_msg, model, base_url or "http://localhost:11434", timeout)
        elif provider == "anthropic":
            if not api_key:
                return {"ok": False, "error": "Anthropic için API anahtarı gerekli."}
            model = model or "claude-sonnet-4-6"
            raw = _call_anthropic(user_msg, model, api_key, timeout)
        elif provider == "openai":
            if not api_key:
                return {"ok": False, "error": "OpenAI için API anahtarı gerekli."}
            model = model or "gpt-4o-mini"
            raw = _call_openai(user_msg, model, api_key, base_url or "https://api.openai.com/v1", timeout)
        else:
            return {"ok": False, "error": f"Bilinmeyen sağlayıcı: {provider}"}
    except requests.exceptions.ConnectionError:
        hint = " (Ollama çalışıyor mu? `ollama serve`)" if provider == "ollama" else ""
        return {"ok": False, "error": f"AI sağlayıcısına bağlanılamadı{hint}."}
    except requests.exceptions.Timeout:
        return {"ok": False, "error": "AI sağlayıcısı zaman aşımına uğradı."}
    except Exception as e:
        return {"ok": False, "error": f"AI hatası: {str(e)[:160]}"}

    data = parse_ai_json(raw)
    if not data:
        return {"ok": False, "error": "AI yanıtı geçerli JSON'a çevrilemedi.",
                "raw": (raw or "")[:300]}
    return {"ok": True, "provider": provider, "model": model, "data": data}


# ---- FIX-KIT: kopyala-yapıştır hazır düzeltmeler ---------------------------
def build_fix_kit(report, ai=None):
    """Motor bulguları + (varsa) AI önerilerinden somut düzeltme blokları üretir."""
    kit = []
    checks = {c["id"]: c for c in report.get("checks", [])}
    meta = report.get("meta", {})
    ai_data = ai.get("data") if ai and ai.get("ok") else None

    def failing(cid):
        c = checks.get(cid)
        return c and c["status"] in ("fail", "warn")

    # 1) Title
    if ai_data and ai_data.get("title_suggestions"):
        opts = "\n".join(f"<!-- seçenek {i+1} -->\n<title>{t}</title>"
                         for i, t in enumerate(ai_data["title_suggestions"][:3]))
        kit.append({"id": "title", "title": "Başlık etiketi (AI önerileri)",
                    "lang": "html", "code": opts,
                    "note": "En uygununu seç, <head> içine koy (60 karakteri aşma)."})
    elif failing("title"):
        kit.append({"id": "title", "title": "Başlık etiketi",
                    "lang": "html",
                    "code": "<title>Hedef Kelime · Marka — Kısa Değer Önerisi</title>",
                    "note": "60 karaktere kadar, hedef kelimeyi öne al."})

    # 2) Meta description
    if ai_data and ai_data.get("meta_description"):
        kit.append({"id": "desc", "title": "Meta açıklama (AI)",
                    "lang": "html",
                    "code": f'<meta name="description" content="{ai_data["meta_description"]}">',
                    "note": "120-160 karakter, eylem çağrılı."})
    elif failing("description"):
        kit.append({"id": "desc", "title": "Meta açıklama",
                    "lang": "html",
                    "code": '<meta name="description" content="Sayfayı 120-160 karakterde özetle, hedef kelimeyi ve net bir eylem çağrısını dahil et.">',
                    "note": "Snippet'i sen kontrol et; boş bırakma."})

    # 3) Viewport
    if failing("viewport"):
        kit.append({"id": "viewport", "title": "Mobil viewport",
                    "lang": "html",
                    "code": '<meta name="viewport" content="width=device-width, initial-scale=1">',
                    "note": "Mobil-öncelikli indeksleme için zorunlu."})

    # 4) Canonical
    if failing("canonical"):
        kit.append({"id": "canonical", "title": "Canonical",
                    "lang": "html",
                    "code": f'<link rel="canonical" href="{meta.get("final_url","https://site.com/sayfa")}">',
                    "note": "Yinelenen URL'leri tek otoriter adrese bağlar."})

    # 5) Open Graph
    if failing("og"):
        url = meta.get("final_url", "https://site.com/sayfa")
        title = (ai_data or {}).get("title_suggestions", ["Sayfa Başlığı"])[0] if ai_data else "Sayfa Başlığı"
        desc = (ai_data or {}).get("meta_description", "Sayfa açıklaması") if ai_data else "Sayfa açıklaması"
        og = (f'<meta property="og:title" content="{title}">\n'
              f'<meta property="og:description" content="{desc}">\n'
              f'<meta property="og:image" content="{url.rstrip("/")}/og-image.jpg">\n'
              f'<meta property="og:url" content="{url}">\n'
              f'<meta property="og:type" content="website">\n'
              f'<meta property="og:locale" content="tr_TR">')
        kit.append({"id": "og", "title": "Open Graph (sosyal paylaşım)",
                    "lang": "html", "code": og,
                    "note": "Link paylaşımında başlık+görsel önizleme çıkar."})

    # 6) JSON-LD Organization (schema yoksa)
    if failing("schema"):
        org = {
            "@context": "https://schema.org", "@type": "Organization",
            "name": "Marka Adı", "url": meta.get("final_url", "https://site.com"),
            "logo": "https://site.com/logo.png",
            "sameAs": ["https://www.linkedin.com/company/...", "https://www.instagram.com/..."],
        }
        kit.append({"id": "schema_org", "title": "Yapısal veri — Organization",
                    "lang": "json",
                    "code": f'<script type="application/ld+json">\n{json.dumps(org, ensure_ascii=False, indent=2)}\n</script>',
                    "note": "Marka bilgisi için <head>'e ekle; alanları doldur."})

    # 7) FAQPage (AI üretti)
    if ai_data and ai_data.get("faq"):
        faq = {
            "@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{
                "@type": "Question", "name": q.get("q", ""),
                "acceptedAnswer": {"@type": "Answer", "text": q.get("a", "")}
            } for q in ai_data["faq"][:6]],
        }
        kit.append({"id": "schema_faq", "title": "Yapısal veri — FAQPage (AI)",
                    "lang": "json",
                    "code": f'<script type="application/ld+json">\n{json.dumps(faq, ensure_ascii=False, indent=2)}\n</script>',
                    "note": "Zengin sonuçta SSS açılır; içeriği sayfada da göster."})

    # 8) robots.txt sitemap satırı
    if failing("sitemap_ref") or failing("robots"):
        root = "https://" + (meta.get("final_url", "https://site.com").split("/")[2] if "//" in meta.get("final_url", "") else "site.com")
        kit.append({"id": "robots", "title": "robots.txt",
                    "lang": "txt",
                    "code": f"User-agent: *\nAllow: /\n\nSitemap: {root}/sitemap.xml",
                    "note": "Kök dizine /robots.txt olarak koy."})

    return kit


if __name__ == "__main__":
    # parse testi
    sample = '```json\n{"intent":"ticari","title_suggestions":["A","B"],"faq":[{"q":"x","a":"y"}]}\n```'
    print("parse:", parse_ai_json(sample))
