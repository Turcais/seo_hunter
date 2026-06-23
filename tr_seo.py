# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · Türkçe SEO Katmanı
Uluslararası araçların kaçırdığı, Türkçe pazara özgü sinyaller:
  • Ateşman okunabilirlik endeksi (Türkçe için geliştirilmiş formül)
  • Türkçe stopword-duyarlı anlamlı kelime analizi
  • URL'de Türkçe karakter / encode tespiti
  • KVKK / çerez onayı varlığı
  • og:locale / Türkçe dil hedefleme

turkish_checks() → (check_tuple_listesi, readability_dict)
check_tuple = (id, category, title, status, value, message, fix, impact)
"""
import re

VOWELS = set("aeıioöuüAEIİOÖUÜ")

# Sık Türkçe stopword'ler (anlamlı kelime / yoğunluk için filtrelenir)
TR_STOP = {
    "ve", "ile", "bir", "bu", "şu", "o", "da", "de", "ki", "mi", "mı", "mu", "mü",
    "için", "ama", "fakat", "ancak", "çünkü", "eğer", "ya", "veya", "hem", "ne",
    "gibi", "kadar", "daha", "çok", "en", "az", "her", "hiç", "tüm", "bütün",
    "ise", "yani", "sonra", "önce", "göre", "üzere", "karşı", "rağmen", "doğru",
    "ben", "sen", "biz", "siz", "onlar", "bizim", "sizin", "benim", "senin", "onun",
    "şey", "olarak", "olan", "oldu", "olur", "var", "yok", "değil", "ya da", "veyahut",
    "ve ya", "ait", "dolayı", "beri", "the", "and", "of", "to", "in", "a", "is",
}

COOKIE_HINTS = re.compile(
    r"(kvkk|çerez|cerez|cookie\s?consent|cookieconsent|cookie-?banner|gizlilik|"
    r"aydınlatma\s?metni|onay\s?ver|kabul\s?et|iubenda|cookiebot|onetrust|tarteaucitron)",
    re.I)


def syllables(word):
    """Türkçe büyük ölçüde sesçil: hece ≈ ünlü sayısı."""
    return sum(1 for ch in word if ch in VOWELS) or 1


def atesman_score(text):
    """Ateşman (1997) Türkçe okunabilirlik: 0(zor)–100+(kolay)."""
    sentences = [s for s in re.split(r"[.!?…]+", text) if s.strip()]
    words = re.findall(r"\b[\wçğıöşüÇĞİÖŞÜ]+\b", text, re.UNICODE)
    n_sent = max(len(sentences), 1)
    n_word = max(len(words), 1)
    n_syl = sum(syllables(w) for w in words)
    avg_syl = n_syl / n_word          # kelime başına hece
    avg_wps = n_word / n_sent         # cümle başına kelime
    score = 198.825 - 40.175 * avg_syl - 2.610 * avg_wps
    return round(max(0, min(score, 110)), 1), n_word, n_sent, round(avg_wps, 1)


def atesman_label(s):
    if s >= 90:
        return "Çok kolay"
    if s >= 70:
        return "Kolay"
    if s >= 50:
        return "Orta"
    if s >= 30:
        return "Zor"
    return "Çok zor"


def turkish_checks(soup, parsed, final_url, raw_html, keyword=None):
    checks = []

    # --- temiz metin ---
    clone = soup
    for s in clone(["script", "style", "noscript"]):
        s.decompose()
    text = clone.get_text(separator=" ", strip=True)

    # --- Ateşman okunabilirlik ---
    score, n_word, n_sent, avg_wps = atesman_score(text)
    label = atesman_label(score)
    readability = {"atesman": score, "label": label, "sentences": n_sent,
                   "words": n_word, "avg_words_per_sentence": avg_wps}
    if n_word < 40:
        readability = {**readability, "note": "Ölçüm için içerik az."}
    elif score >= 70:
        checks.append(("atesman", "Türkçe", "Okunabilirlik (Ateşman)", "pass",
                       f"{score} · {label}",
                       "Metin Türkçe okuyucu için kolay anlaşılır.", "", "medium"))
    elif score >= 50:
        checks.append(("atesman", "Türkçe", "Okunabilirlik (Ateşman)", "warn",
                       f"{score} · {label}",
                       f"Metin orta zorlukta (ort. {avg_wps} kelime/cümle). Web için daha akıcı olabilir.",
                       "Uzun cümleleri böl, sade kelimeler seç; cümle başına 15-20 kelimeyi hedefle.", "medium"))
    else:
        checks.append(("atesman", "Türkçe", "Okunabilirlik (Ateşman)", "fail",
                       f"{score} · {label}",
                       f"Metin Türkçe için zor okunuyor (ort. {avg_wps} kelime/cümle); kullanıcı erken terk eder.",
                       "Cümleleri kısalt, teknik jargonu azalt, paragrafları küçült.", "high"))

    # --- URL'de Türkçe karakter / encode ---
    path = parsed.path or ""
    has_tr = bool(re.search(r"[çğıöşüÇĞİÖŞÜ]", path)) or "%C3" in path.upper() or "%C4" in path.upper()
    if has_tr:
        checks.append(("tr_url", "Türkçe", "URL'de Türkçe karakter", "warn",
                       path[:50],
                       "URL'de Türkçe karakter / encode var; bazı paylaşımlarda bozuk görünür ve SEO'da zayıftır.",
                       "Slug'ı ASCII'ye çevir: 'çelik-takım' → 'celik-takim'. Türkçe karakterleri sadeleştir.", "medium"))
    else:
        checks.append(("tr_url", "Türkçe", "URL'de Türkçe karakter", "pass",
                       "temiz", "URL ASCII; paylaşım ve tarayıcı uyumlu.", "", "low"))

    # --- KVKK / çerez onayı ---
    consent = bool(COOKIE_HINTS.search(raw_html))
    if consent:
        checks.append(("kvkk", "Türkçe", "KVKK / çerez onayı", "pass", "tespit edildi",
                       "Çerez/KVKK onay unsuru bulundu.", "", "medium"))
    else:
        checks.append(("kvkk", "Türkçe", "KVKK / çerez onayı", "warn", "bulunamadı",
                       "Çerez/KVKK onay bandı tespit edilemedi; Türkiye'de yasal yükümlülük ve güven unsuru.",
                       "KVKK uyumlu çerez onay bandı + aydınlatma metni ekle.", "medium"))

    # --- og:locale / dil hedefleme ---
    locale = soup.find("meta", property=re.compile("og:locale", re.I))
    html_lang = (soup.find("html").get("lang") if soup.find("html") else "") or ""
    if "tr" in html_lang.lower() or (locale and "tr" in (locale.get("content", "").lower())):
        checks.append(("tr_locale", "Türkçe", "Türkçe dil hedefleme", "pass",
                       html_lang or "og:locale tr",
                       "Sayfa Türkçe olarak işaretli.", "", "low"))
    else:
        checks.append(("tr_locale", "Türkçe", "Türkçe dil hedefleme", "info",
                       html_lang or "yok",
                       "Türkçe dil sinyali zayıf (lang/og:locale).",
                       'Türkçe sayfa ise <html lang="tr"> ve og:locale="tr_TR" ver.', "low"))

    # --- Türkçe anlamlı kelime analizi (stopword filtreli) ---
    words = [w.lower() for w in re.findall(r"\b[\wçğıöşüÇĞİÖŞÜ]+\b", text.lower()) if len(w) > 2]
    meaningful = [w for w in words if w not in TR_STOP]
    from collections import Counter
    top = Counter(meaningful).most_common(8)
    readability["top_terms"] = [{"term": t, "count": c} for t, c in top]

    if keyword:
        kw = keyword.lower()
        # stopword filtreli yoğunluk (gerçek anlamlı yoğunluk)
        occ = sum(1 for w in meaningful if w == kw) or text.lower().count(kw)
        dens = round(occ / max(len(meaningful), 1) * 100, 2)
        readability["keyword_meaningful_density"] = dens
        in_top = any(t["term"] == kw for t in readability["top_terms"])
        if occ == 0:
            pass  # ana motorun kw kontrolü zaten yakalıyor
        elif in_top:
            checks.append(("tr_kw_focus", "Türkçe", "Konu odağı (anlamlı yoğunluk)", "pass",
                           f"%{dens} · en sık terimlerde",
                           "Hedef kelime, stopword'ler hariç en sık geçen terimler arasında — güçlü konu odağı.", "", "medium"))
        else:
            top_terms = ", ".join(t["term"] for t in readability["top_terms"][:3])
            checks.append(("tr_kw_focus", "Türkçe", "Konu odağı (anlamlı yoğunluk)", "warn",
                           f"%{dens} · odakta değil",
                           f"Hedef kelime en sık terimler arasında değil (öne çıkanlar: {top_terms}). Sayfa konusu dağınık olabilir.",
                           "İçeriği hedef kelime ve eş anlamlıları etrafında derinleştir.", "medium"))

    return checks, readability


if __name__ == "__main__":
    import sys
    from bs4 import BeautifulSoup
    from urllib.parse import urlparse
    import requests
    u = sys.argv[1] if len(sys.argv) > 1 else "https://github.com"
    r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"})
    soup = BeautifulSoup(r.text, "lxml")
    chk, rd = turkish_checks(soup, urlparse(r.url), r.url, r.text)
    print("readability:", rd)
    for c in chk:
        print(c[3].upper(), "|", c[2], "|", c[4])
