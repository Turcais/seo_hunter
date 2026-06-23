# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı SEO Denetim Motoru
Tek URL'yi derinlemesine tarar; meta, içerik, link ve teknik katmanlarda
~45 kontrol çalıştırır, ağırlıklı puan üretir ve her bulgu için Türkçe
"nasıl düzeltilir" aksiyonu döndürür.

Dışa bağımlılık: requests, beautifulsoup4, lxml
Backlink / Domain Authority gibi off-page metrikler harici API gerektirir
(Ahrefs/Moz/SEMrush) — bunlar ayrı modül olarak eklenir, motor on-page +
teknik tarafta tam kapsam verir.
"""

import re
import time
import socket
import ssl
from collections import Counter
from urllib.parse import urlparse, urljoin

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (compatible; AvciSEOBot/1.0; +https://2187labs.com/bot) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# Bulgu etkisine göre puan ağırlığı
W = {"high": 5, "medium": 3, "low": 1}

# Türkçe + İngilizce zayıf çapa metinleri (anchor)
WEAK_ANCHORS = {
    "buraya", "buraya tıkla", "tıkla", "tıklayın", "tıklayınız", "devamı",
    "devamını oku", "daha fazla", "oku", "link", "bağlantı", "click here",
    "click", "here", "read more", "more", "this", "link", "website", "page",
}


class Check:
    """Tek bir denetim sonucu."""
    __slots__ = ("id", "category", "title", "status", "value", "message",
                 "fix", "impact")

    def __init__(self, id, category, title, status, value, message, fix, impact):
        self.id = id
        self.category = category
        self.title = title
        self.status = status        # pass | warn | fail | info
        self.value = value
        self.message = message
        self.fix = fix
        self.impact = impact        # high | medium | low

    def as_dict(self):
        return {
            "id": self.id, "category": self.category, "title": self.title,
            "status": self.status, "value": self.value, "message": self.message,
            "fix": self.fix, "impact": self.impact,
        }


class SEOAnalyzer:
    def __init__(self, url, keyword=None, timeout=20):
        self.input_url = url.strip()
        self.keyword = (keyword or "").strip().lower() or None
        self.timeout = timeout
        self.checks = []
        self.error = None
        self.meta = {}
        self.tr_mode = True
        self.readability = None

    # ---- yardımcılar -------------------------------------------------------
    def add(self, *args):
        self.checks.append(Check(*args))

    def _norm_url(self):
        u = self.input_url
        if not re.match(r"^https?://", u, re.I):
            u = "https://" + u
        return u

    # ---- ana akış ----------------------------------------------------------
    def run(self):
        """Tek başına: kendi indirir, robots/sitemap dahil tam denetim."""
        url = self._norm_url()
        try:
            t0 = time.time()
            resp = requests.get(url, headers={"User-Agent": UA},
                                timeout=self.timeout, allow_redirects=True)
            self._elapsed = round((time.time() - t0) * 1000)
        except requests.exceptions.SSLError:
            self.error = "SSL sertifikası doğrulanamadı — site HTTPS yapılandırmasını kontrol et."
            return self.result()
        except requests.exceptions.ConnectionError:
            self.error = "Bağlantı kurulamadı — alan adı çözülemiyor veya sunucu yanıt vermiyor."
            return self.result()
        except requests.exceptions.Timeout:
            self.error = f"Sunucu {self.timeout} sn içinde yanıt vermedi (zaman aşımı)."
            return self.result()
        except Exception as e:
            self.error = f"Beklenmeyen hata: {e}"
            return self.result()
        return self._analyze(resp, self._elapsed, check_site_files=True)

    def analyze_prefetched(self, resp, elapsed, check_site_files=False):
        """Crawler için: hazır indirilmiş yanıtı analiz eder, çift indirme yapmaz."""
        return self._analyze(resp, elapsed, check_site_files=check_site_files)

    def _analyze(self, resp, elapsed, check_site_files=True):
        final_url = resp.url
        parsed = urlparse(final_url)
        soup = BeautifulSoup(resp.text, "lxml")

        _t = soup.title.get_text(strip=True) if soup.title else ""
        _md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        _h1 = soup.find("h1")
        self.meta = {
            "input_url": self.input_url,
            "final_url": final_url,
            "status_code": resp.status_code,
            "elapsed_ms": elapsed,
            "redirects": len(resp.history),
            "redirect_chain": [r.url for r in resp.history] + [final_url] if resp.history else [],
            "page_bytes": len(resp.content),
            "keyword": self.keyword,
            "page_title": _t,
            "page_desc": (_md.get("content") or "").strip() if _md else "",
            "page_h1": _h1.get_text(strip=True) if _h1 else "",
        }

        # kontrol grupları
        self._check_http(resp, parsed, elapsed)
        self._check_security_headers(resp)
        self._check_meta(soup, parsed, final_url)
        self._check_headings(soup)
        self._check_content(soup, resp.text)
        self._check_images(soup)
        self._check_links(soup, final_url, parsed)
        self._check_structured_data(soup)
        self._check_social(soup)
        if self.keyword:
            self._check_keyword(soup, final_url)
        if self.tr_mode:
            try:
                from tr_seo import turkish_checks
                tr_checks, self.readability = turkish_checks(
                    BeautifulSoup(resp.text, "lxml"), parsed, final_url,
                    resp.text, self.keyword)
                for t in tr_checks:
                    self.add(*t)
            except Exception:
                pass
        if check_site_files:
            self._check_robots_sitemap(parsed)

        return self.result()

    # ---- HTTP / sunucu -----------------------------------------------------
    def _check_http(self, resp, parsed, elapsed):
        # HTTPS
        if parsed.scheme == "https":
            self.add("https", "Teknik", "HTTPS / SSL", "pass",
                     "HTTPS aktif", "Site güvenli bağlantı üzerinden sunuluyor.",
                     "", "high")
        else:
            self.add("https", "Teknik", "HTTPS / SSL", "fail",
                     "HTTP (güvensiz)",
                     "Site şifrelenmemiş HTTP üzerinden sunuluyor. Google bunu sıralama negatifi sayar ve tarayıcılar 'güvenli değil' uyarısı basar.",
                     "Hosting/CDN üzerinden SSL sertifikası kur (Let's Encrypt ücretsiz). Tüm HTTP isteklerini 301 ile HTTPS'e yönlendir.",
                     "high")

        # Durum kodu
        sc = resp.status_code
        if sc == 200:
            self.add("status", "Teknik", "HTTP durum kodu", "pass", str(sc),
                     "Sayfa 200 OK ile döndü.", "", "high")
        elif 300 <= sc < 400:
            self.add("status", "Teknik", "HTTP durum kodu", "warn", str(sc),
                     "Sayfa yönlendirme döndürüyor.", "Nihai hedefi doğrudan ver.", "medium")
        else:
            self.add("status", "Teknik", "HTTP durum kodu", "fail", str(sc),
                     f"Sunucu {sc} döndürdü — sayfa düzgün sunulmuyor.",
                     "Sunucu/uygulama loglarını kontrol et, 200 dönmesini sağla.", "high")

        # Yönlendirme zinciri
        n = len(resp.history)
        if n == 0:
            self.add("redirects", "Teknik", "Yönlendirme zinciri", "pass", "0 yönlendirme",
                     "Doğrudan sunuluyor, zincir yok.", "", "low")
        elif n <= 1:
            self.add("redirects", "Teknik", "Yönlendirme zinciri", "warn", f"{n} yönlendirme",
                     "Tek yönlendirme var (genelde http→https veya www). Kabul edilebilir.",
                     "İç linkleri doğrudan nihai URL'ye ver ki yönlendirme yükü oluşmasın.", "low")
        else:
            self.add("redirects", "Teknik", "Yönlendirme zinciri", "fail", f"{n} yönlendirme",
                     "Birden fazla yönlendirme zincirde art arda geliyor; link gücü ve hız kaybı yaratır.",
                     "Zinciri tek 301'e indir; ara durakları kaldır.", "medium")

        # Yanıt süresi
        if elapsed < 600:
            self.add("ttfb", "Teknik", "Yanıt süresi", "pass", f"{elapsed} ms",
                     "Sunucu yanıtı hızlı.", "", "medium")
        elif elapsed < 1500:
            self.add("ttfb", "Teknik", "Yanıt süresi", "warn", f"{elapsed} ms",
                     "Yanıt süresi orta; iyileştirme alanı var.",
                     "Önbellekleme (cache), CDN ve sunucu tarafı sorgu optimizasyonu uygula.", "medium")
        else:
            self.add("ttfb", "Teknik", "Yanıt süresi", "fail", f"{elapsed} ms",
                     "Sunucu yavaş yanıt veriyor; Core Web Vitals ve sıralamayı etkiler.",
                     "TTFB'yi düşür: tam sayfa cache, opcode cache, CDN, veritabanı indeksleri.", "high")

        # Sayfa boyutu
        kb = round(len(resp.content) / 1024)
        if kb < 500:
            self.add("pagesize", "Teknik", "HTML sayfa boyutu", "pass", f"{kb} KB",
                     "HTML boyutu makul.", "", "low")
        elif kb < 1500:
            self.add("pagesize", "Teknik", "HTML sayfa boyutu", "warn", f"{kb} KB",
                     "HTML biraz şişkin.", "Gereksiz inline kod/yorumları temizle, lazy-load uygula.", "low")
        else:
            self.add("pagesize", "Teknik", "HTML sayfa boyutu", "fail", f"{kb} KB",
                     "HTML çok büyük; ilk yükleme yavaşlar.",
                     "Inline CSS/JS'i dış dosyaya al, render-blocking kaynakları azalt, minify et.", "medium")

        # Sıkıştırma
        enc = resp.headers.get("Content-Encoding", "").lower()
        if enc in ("gzip", "br", "deflate", "zstd"):
            self.add("compression", "Teknik", "Sıkıştırma", "pass", enc,
                     f"Yanıt {enc} ile sıkıştırılmış.", "", "medium")
        else:
            self.add("compression", "Teknik", "Sıkıştırma", "fail", "yok",
                     "Sunucu metin sıkıştırması uygulamıyor; transfer boyutu gereksiz büyük.",
                     "Sunucuda gzip veya brotli sıkıştırmayı aç (nginx: gzip on / brotli on).", "medium")

    # ---- güvenlik başlıkları ----------------------------------------------
    def _check_security_headers(self, resp):
        h = {k.lower(): v for k, v in resp.headers.items()}

        if "strict-transport-security" in h:
            self.add("hsts", "Teknik", "HSTS başlığı", "pass", "var",
                     "HTTPS zorlama başlığı mevcut.", "", "low")
        else:
            self.add("hsts", "Teknik", "HSTS başlığı", "warn", "yok",
                     "Strict-Transport-Security başlığı yok.",
                     "Başlık ekle: Strict-Transport-Security: max-age=31536000; includeSubDomains", "low")

        if "x-content-type-options" in h:
            self.add("xcto", "Teknik", "X-Content-Type-Options", "pass", "var",
                     "MIME-sniffing koruması aktif.", "", "low")
        else:
            self.add("xcto", "Teknik", "X-Content-Type-Options", "warn", "yok",
                     "X-Content-Type-Options başlığı yok.",
                     "Başlık ekle: X-Content-Type-Options: nosniff", "low")

        if "content-security-policy" in h or "x-frame-options" in h:
            self.add("clickjack", "Teknik", "Çerçeveleme koruması", "pass", "var",
                     "CSP veya X-Frame-Options mevcut.", "", "low")
        else:
            self.add("clickjack", "Teknik", "Çerçeveleme koruması", "warn", "yok",
                     "Clickjacking'e karşı X-Frame-Options/CSP yok.",
                     "Ekle: X-Frame-Options: SAMEORIGIN (veya CSP frame-ancestors).", "low")

    # ---- meta / head -------------------------------------------------------
    def _check_meta(self, soup, parsed, final_url):
        # Title
        title_tag = soup.title
        title = title_tag.get_text(strip=True) if title_tag else ""
        if not title:
            self.add("title", "Meta", "Başlık etiketi (title)", "fail", "yok",
                     "Sayfada <title> yok. Arama sonuçlarında gösterilecek başlık yok demektir.",
                     "60 karaktere kadar, hedef kelimeyi öne alan açıklayıcı bir <title> ekle.", "high")
        else:
            ln = len(title)
            if 30 <= ln <= 60:
                self.add("title", "Meta", "Başlık etiketi (title)", "pass", f"{ln} krk · {title}",
                         "Başlık uzunluğu ideal aralıkta.", "", "high")
            elif ln < 30:
                self.add("title", "Meta", "Başlık etiketi (title)", "warn", f"{ln} krk · {title}",
                         "Başlık çok kısa; SERP alanını yeterince kullanmıyor.",
                         "30-60 karaktere çıkar, ikincil kelime/marka ekle.", "high")
            else:
                self.add("title", "Meta", "Başlık etiketi (title)", "warn", f"{ln} krk · {title}",
                         "Başlık çok uzun; Google ~60 karakterden sonrasını kırpar.",
                         "Önemli kelimeleri ilk 60 karaktere taşı.", "high")

        # Meta description
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        desc = (md.get("content") or "").strip() if md else ""
        if not desc:
            self.add("description", "Meta", "Meta açıklama", "fail", "yok",
                     "Meta açıklama yok; Google snippet'i kendisi üretir, tıklama oranı düşebilir.",
                     "120-160 karakter, eylem çağrısı ve hedef kelime içeren açıklama yaz.", "high")
        else:
            ln = len(desc)
            if 120 <= ln <= 160:
                self.add("description", "Meta", "Meta açıklama", "pass", f"{ln} krk",
                         "Açıklama uzunluğu ideal.", "", "high")
            elif ln < 120:
                self.add("description", "Meta", "Meta açıklama", "warn", f"{ln} krk",
                         "Açıklama kısa; snippet alanını tam kullanmıyor.",
                         "120-160 karaktere çıkar.", "medium")
            else:
                self.add("description", "Meta", "Meta açıklama", "warn", f"{ln} krk",
                         "Açıklama uzun; Google sonunu kırpacak.",
                         "160 karaktere indir.", "medium")

        # Canonical
        can = soup.find("link", attrs={"rel": re.compile("canonical", re.I)})
        if can and can.get("href"):
            self.add("canonical", "Meta", "Canonical etiketi", "pass", can["href"],
                     "Canonical tanımlı; yinelenen içerik riski azalır.", "", "medium")
        else:
            self.add("canonical", "Meta", "Canonical etiketi", "warn", "yok",
                     "rel=canonical yok; parametreli/yinelenen URL'ler ayrı sayfa sayılabilir.",
                     "<head> içine kendine işaret eden canonical ekle.", "medium")

        # robots meta
        mr = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
        robots_val = (mr.get("content") or "").lower() if mr else ""
        if "noindex" in robots_val:
            self.add("metarobots", "Meta", "Meta robots", "fail", robots_val,
                     "Sayfa noindex ile işaretli — Google indekslemez.",
                     "Bu sayfanın indekslenmesini istiyorsan noindex'i kaldır.", "high")
        else:
            self.add("metarobots", "Meta", "Meta robots", "pass", robots_val or "index (varsayılan)",
                     "İndekslemeyi engelleyen direktif yok.", "", "medium")

        # viewport
        vp = soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})
        if vp:
            self.add("viewport", "Meta", "Viewport (mobil)", "pass", vp.get("content", ""),
                     "Mobil viewport tanımlı.", "", "high")
        else:
            self.add("viewport", "Meta", "Viewport (mobil)", "fail", "yok",
                     "Viewport meta yok; mobilde düzgün ölçeklenmez. Mobil-öncelikli indekslemede kritik.",
                     '<meta name="viewport" content="width=device-width, initial-scale=1"> ekle.', "high")

        # charset
        cs = soup.find("meta", charset=True) or soup.find(
            "meta", attrs={"http-equiv": re.compile("content-type", re.I)})
        if cs:
            self.add("charset", "Meta", "Karakter kodlaması", "pass",
                     cs.get("charset", "tanımlı"),
                     "Charset tanımlı.", "", "low")
        else:
            self.add("charset", "Meta", "Karakter kodlaması", "warn", "yok",
                     "Charset bildirilmemiş; Türkçe karakterlerde bozulma riski.",
                     '<meta charset="utf-8"> ekle (head içinde olabildiğince erken).', "low")

        # lang
        html_tag = soup.find("html")
        lang = html_tag.get("lang") if html_tag else None
        if lang:
            self.add("lang", "Meta", "Dil özniteliği", "pass", lang,
                     "html lang tanımlı.", "", "low")
        else:
            self.add("lang", "Meta", "Dil özniteliği", "warn", "yok",
                     "<html> etiketinde lang yok; erişilebilirlik ve dil hedefleme zayıflar.",
                     '<html lang="tr"> olarak ayarla.', "low")

        # hreflang
        hreflangs = soup.find_all("link", attrs={"rel": re.compile("alternate", re.I), "hreflang": True})
        if hreflangs:
            self.add("hreflang", "Meta", "hreflang", "info", f"{len(hreflangs)} dil",
                     "Çok dilli hreflang tanımlı (5 dilli yapınla uyumlu).", "", "low")

        # favicon
        fav = soup.find("link", attrs={"rel": re.compile("icon", re.I)})
        if fav:
            self.add("favicon", "Meta", "Favicon", "pass", "var",
                     "Favicon tanımlı.", "", "low")
        else:
            self.add("favicon", "Meta", "Favicon", "warn", "yok",
                     "Favicon yok; marka tanınırlığı ve SERP görünümü zayıflar.",
                     '<link rel="icon" href="/favicon.ico"> ekle.', "low")

    # ---- başlık hiyerarşisi -----------------------------------------------
    def _check_headings(self, soup):
        h1s = soup.find_all("h1")
        if len(h1s) == 0:
            self.add("h1", "İçerik", "H1 başlığı", "fail", "0 adet",
                     "Sayfada H1 yok; arama motoruna ana konuyu söyleyen en güçlü sinyal eksik.",
                     "Sayfanın ana konusunu ve hedef kelimeyi içeren tek bir H1 ekle.", "high")
        elif len(h1s) == 1:
            txt = h1s[0].get_text(strip=True)[:80]
            self.add("h1", "İçerik", "H1 başlığı", "pass", f"1 adet · {txt}",
                     "Tek ve net bir H1 var.", "", "high")
        else:
            self.add("h1", "İçerik", "H1 başlığı", "warn", f"{len(h1s)} adet",
                     "Birden fazla H1 var; ana konu sinyali dağılıyor.",
                     "Tek H1 bırak, diğerlerini H2/H3'e indir.", "medium")

        # hiyerarşi atlama kontrolü
        levels = []
        for tag in soup.find_all(re.compile("^h[1-6]$")):
            levels.append(int(tag.name[1]))
        skips = []
        prev = 0
        for lv in levels:
            if prev and lv > prev + 1:
                skips.append((prev, lv))
            prev = lv
        counts = Counter(f"h{i}" for i in levels)
        summary = " · ".join(f"{k.upper()}:{v}" for k, v in sorted(counts.items()))
        if not levels:
            self.add("hstruct", "İçerik", "Başlık yapısı", "fail", "başlık yok",
                     "Sayfada hiç başlık etiketi yok; içerik yapısı tanımsız.",
                     "İçeriği H1→H2→H3 hiyerarşisiyle bölümle.", "medium")
        elif skips:
            self.add("hstruct", "İçerik", "Başlık yapısı", "warn", summary,
                     f"Başlık seviyeleri atlanıyor (ör. H{skips[0][0]}'den H{skips[0][1]}'e).",
                     "Seviye atlama; H2'den sonra H4'e değil H3'e geç.", "low")
        else:
            self.add("hstruct", "İçerik", "Başlık yapısı", "pass", summary,
                     "Başlık hiyerarşisi tutarlı.", "", "low")

    # ---- içerik ------------------------------------------------------------
    def _check_content(self, soup, raw_html):
        for s in soup(["script", "style", "noscript"]):
            s.decompose()
        text = soup.get_text(separator=" ", strip=True)
        words = re.findall(r"\b[\wçğıöşüÇĞİÖŞÜ]+\b", text, re.UNICODE)
        wc = len(words)

        if wc >= 600:
            self.add("wordcount", "İçerik", "Kelime sayısı", "pass", f"{wc} kelime",
                     "İçerik hacmi güçlü.", "", "high")
        elif wc >= 300:
            self.add("wordcount", "İçerik", "Kelime sayısı", "warn", f"{wc} kelime",
                     "İçerik orta hacimde; rekabetçi kelimelerde yetersiz kalabilir.",
                     "Özgün, derinlikli içerikle 600+ kelimeye çıkar.", "medium")
        else:
            self.add("wordcount", "İçerik", "Kelime sayısı", "fail", f"{wc} kelime",
                     "İçerik çok az (thin content); Google zayıf bulur.",
                     "Kullanıcı niyetini karşılayan özgün içerik ekle (en az 300+, ideal 600+).", "high")

        # text/HTML oranı
        html_len = len(raw_html) or 1
        ratio = round(len(text) / html_len * 100, 1)
        if ratio >= 10:
            self.add("textratio", "İçerik", "Metin/HTML oranı", "pass", f"%{ratio}",
                     "Görünür metin oranı sağlıklı.", "", "low")
        else:
            self.add("textratio", "İçerik", "Metin/HTML oranı", "warn", f"%{ratio}",
                     "Metin/HTML oranı düşük; kod, metne göre fazla şişkin.",
                     "Gereksiz inline kodu azalt, görünür içeriği artır.", "low")

    # ---- görseller ---------------------------------------------------------
    def _check_images(self, soup):
        imgs = soup.find_all("img")
        if not imgs:
            self.add("imgalt", "İçerik", "Görsel alt metinleri", "info", "görsel yok",
                     "Sayfada <img> bulunamadı.", "", "low")
            return
        missing = [i for i in imgs if not (i.get("alt") or "").strip()]
        total = len(imgs)
        miss = len(missing)
        if miss == 0:
            self.add("imgalt", "İçerik", "Görsel alt metinleri", "pass", f"{total}/{total} alt'lı",
                     "Tüm görsellerin alt metni var.", "", "medium")
        elif miss / total < 0.3:
            self.add("imgalt", "İçerik", "Görsel alt metinleri", "warn",
                     f"{miss}/{total} alt'sız",
                     "Bazı görsellerde alt metni eksik; erişilebilirlik ve görsel SEO kaybı.",
                     "Her görsele içeriği betimleyen kısa, anlamlı alt metni ekle.", "medium")
        else:
            self.add("imgalt", "İçerik", "Görsel alt metinleri", "fail",
                     f"{miss}/{total} alt'sız",
                     "Görsellerin büyük kısmı alt metinsiz.",
                     "Tüm görsellere alt metni ekle; dekoratif olanlara alt=\"\" ver.", "medium")

        # lazy loading ipucu
        lazy = [i for i in imgs if (i.get("loading") or "").lower() == "lazy"]
        if total >= 5 and len(lazy) / total < 0.3:
            self.add("imglazy", "Teknik", "Görsel lazy-load", "warn",
                     f"{len(lazy)}/{total}",
                     "Çoğu görsel lazy-load kullanmıyor; ilk yükleme ağırlaşıyor.",
                     'Ekran dışı görsellere loading="lazy" ekle.', "low")

    # ---- linkler -----------------------------------------------------------
    def _check_links(self, soup, base_url, parsed):
        host = parsed.netloc
        internal, external, empty, weak = 0, 0, 0, []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full = urljoin(base_url, href)
            link_host = urlparse(full).netloc
            if link_host == host or not link_host:
                internal += 1
            else:
                external += 1
            anchor = a.get_text(strip=True).lower()
            if not anchor and not a.find("img"):
                empty += 1
            elif anchor in WEAK_ANCHORS:
                weak.append(anchor)

        if internal >= 3:
            self.add("internal", "Linkler", "İç linkler", "pass", f"{internal} adet",
                     "İç link yapısı tarama ve link gücü dağıtımı için yeterli.", "", "medium")
        elif internal >= 1:
            self.add("internal", "Linkler", "İç linkler", "warn", f"{internal} adet",
                     "İç link sayısı az; sayfa site içinde zayıf bağlı.",
                     "İlgili iç sayfalara açıklayıcı çapa metinleriyle bağlantı ver.", "medium")
        else:
            self.add("internal", "Linkler", "İç linkler", "fail", "0 adet",
                     "Hiç iç link yok; sayfa öksüz (orphan) kalır, tarayıcı derine inemez.",
                     "İlgili sayfalara en az birkaç iç link ekle.", "high")

        self.add("external", "Linkler", "Dış linkler", "info", f"{external} adet",
                 "Konuyla ilgili otoriter dış kaynaklara link, güven sinyali olabilir.", "", "low")

        if empty:
            self.add("emptylink", "Linkler", "Boş çapa metni", "warn", f"{empty} adet",
                     "Metni ve görseli olmayan link(ler) var; tarayıcı ve ekran okuyucu bağlamı anlamaz.",
                     "Her linke anlamlı metin ver veya aria-label ekle.", "low")

        if weak:
            cnt = Counter(weak)
            top = ", ".join(f'"{k}"' for k, _ in cnt.most_common(3))
            self.add("weakanchor", "Linkler", "Zayıf çapa metni", "warn",
                     f"{len(weak)} adet · {top}",
                     'Genel çapa metinleri ("buraya tıkla", "devamı") hedef sayfa hakkında sinyal taşımaz.',
                     "Çapa metnini hedef sayfanın konusuyla değiştir.", "low")

    # ---- yapısal veri ------------------------------------------------------
    def _check_structured_data(self, soup):
        ld = soup.find_all("script", attrs={"type": "application/ld+json"})
        micro = soup.find_all(attrs={"itemscope": True})
        if ld:
            self.add("schema", "Meta", "Yapısal veri (Schema.org)", "pass",
                     f"{len(ld)} JSON-LD bloğu",
                     "JSON-LD yapısal veri mevcut; zengin sonuç (rich result) uygunluğu var.", "", "medium")
        elif micro:
            self.add("schema", "Meta", "Yapısal veri (Schema.org)", "warn",
                     f"{len(micro)} microdata",
                     "Microdata var ama JSON-LD yok.",
                     "Google JSON-LD'yi tercih eder; Organization/LocalBusiness/Product şemalarını JSON-LD'ye taşı.", "low")
        else:
            self.add("schema", "Meta", "Yapısal veri (Schema.org)", "warn", "yok",
                     "Yapısal veri yok; zengin sonuç fırsatlarını kaçırıyorsun.",
                     "Sayfa tipine uygun JSON-LD ekle (Organization, BreadcrumbList, Product, FAQPage).", "medium")

    # ---- sosyal / OG -------------------------------------------------------
    def _check_social(self, soup):
        og = {m.get("property"): m.get("content")
              for m in soup.find_all("meta", property=re.compile("^og:", re.I))}
        needed = ["og:title", "og:description", "og:image"]
        missing = [k for k in needed if not og.get(k)]
        if not missing:
            self.add("og", "Meta", "Open Graph", "pass", "tam",
                     "Sosyal paylaşım için OG etiketleri tam.", "", "low")
        elif og:
            self.add("og", "Meta", "Open Graph", "warn", f"eksik: {', '.join(missing)}",
                     "Bazı Open Graph etiketleri eksik; sosyal paylaşım önizlemesi zayıf görünür.",
                     "Eksik og:title/og:description/og:image etiketlerini ekle.", "low")
        else:
            self.add("og", "Meta", "Open Graph", "warn", "yok",
                     "Open Graph etiketleri yok; link paylaşımında başlık/görsel önizleme çıkmaz.",
                     "og:title, og:description, og:image ve og:url ekle.", "low")

        tw = soup.find("meta", attrs={"name": re.compile("^twitter:card$", re.I)})
        if tw:
            self.add("twitter", "Meta", "Twitter Card", "pass", tw.get("content", "var"),
                     "Twitter Card tanımlı.", "", "low")
        else:
            self.add("twitter", "Meta", "Twitter Card", "info", "yok",
                     "Twitter Card yok (OG varsa X genelde ondan türetir).",
                     'İstersen <meta name="twitter:card" content="summary_large_image"> ekle.', "low")

    # ---- hedef kelime ------------------------------------------------------
    def _check_keyword(self, soup, url):
        kw = self.keyword
        title = (soup.title.get_text() if soup.title else "").lower()
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        desc = (md.get("content") or "").lower() if md else ""
        h1 = soup.find("h1")
        h1t = h1.get_text().lower() if h1 else ""
        body = soup.get_text(separator=" ", strip=True).lower()
        words = re.findall(r"\b[\wçğıöşüÇĞİÖŞÜ]+\b", body)
        occ = body.count(kw)
        density = round(occ / max(len(words), 1) * 100, 2)

        for fld, val, label, impact in [
            ("kw_title", title, "Başlıkta hedef kelime", "high"),
            ("kw_h1", h1t, "H1'de hedef kelime", "high"),
            ("kw_desc", desc, "Açıklamada hedef kelime", "medium"),
            ("kw_url", url.lower(), "URL'de hedef kelime", "medium"),
        ]:
            if kw in val:
                self.add(fld, "Anahtar Kelime", label, "pass", "var",
                         f"'{kw}' {label.lower().split(' ')[0]} içinde geçiyor.", "", impact)
            else:
                self.add(fld, "Anahtar Kelime", label, "warn", "yok",
                         f"Hedef kelime '{kw}' burada geçmiyor.",
                         f"'{kw}' kelimesini doğal şekilde buraya ekle.", impact)

        if occ == 0:
            self.add("kw_density", "Anahtar Kelime", "Kelime yoğunluğu", "fail", "%0",
                     f"'{kw}' içerikte hiç geçmiyor.",
                     "Hedef kelimeyi içerikte doğal şekilde kullan (~%1-2 yoğunluk).", "high")
        elif density > 4:
            self.add("kw_density", "Anahtar Kelime", "Kelime yoğunluğu", "warn", f"%{density} ({occ} kez)",
                     "Yoğunluk yüksek; aşırı optimizasyon (keyword stuffing) riski.",
                     "Kelime tekrarını azalt, eş anlamlı ve ilgili terimler kullan.", "medium")
        else:
            self.add("kw_density", "Anahtar Kelime", "Kelime yoğunluğu", "pass", f"%{density} ({occ} kez)",
                     "Kelime yoğunluğu sağlıklı aralıkta.", "", "medium")

    # ---- robots.txt & sitemap ---------------------------------------------
    def _check_robots_sitemap(self, parsed):
        root = f"{parsed.scheme}://{parsed.netloc}"
        # robots.txt
        try:
            r = requests.get(root + "/robots.txt", headers={"User-Agent": UA}, timeout=8)
            if r.status_code == 200 and r.text.strip():
                self.add("robots", "Teknik", "robots.txt", "pass", "erişilebilir",
                         "robots.txt mevcut.", "", "medium")
                if "sitemap:" in r.text.lower():
                    self.add("sitemap_ref", "Teknik", "Sitemap referansı", "pass", "var",
                             "robots.txt içinde sitemap bildirilmiş.", "", "low")
                else:
                    self.add("sitemap_ref", "Teknik", "Sitemap referansı", "warn", "yok",
                             "robots.txt'de Sitemap satırı yok.",
                             "robots.txt'e 'Sitemap: {}/sitemap.xml' ekle.".format(root), "low")
            else:
                self.add("robots", "Teknik", "robots.txt", "warn", f"HTTP {r.status_code}",
                         "robots.txt bulunamadı.",
                         "Tarayıcı yönergeleri için kök dizine robots.txt ekle.", "medium")
        except Exception:
            self.add("robots", "Teknik", "robots.txt", "warn", "erişilemedi",
                     "robots.txt kontrol edilemedi.", "Kök dizinde erişilebilir olduğundan emin ol.", "low")

        # sitemap.xml
        try:
            s = requests.get(root + "/sitemap.xml", headers={"User-Agent": UA}, timeout=8)
            if s.status_code == 200 and ("<urlset" in s.text or "<sitemapindex" in s.text):
                self.add("sitemap", "Teknik", "XML Sitemap", "pass", "erişilebilir",
                         "sitemap.xml mevcut ve geçerli.", "", "medium")
            else:
                self.add("sitemap", "Teknik", "XML Sitemap", "warn", f"HTTP {s.status_code}",
                         "sitemap.xml bulunamadı.",
                         "XML sitemap üret ve Search Console'a gönder.", "medium")
        except Exception:
            self.add("sitemap", "Teknik", "XML Sitemap", "warn", "erişilemedi",
                     "sitemap.xml kontrol edilemedi.", "Kök dizinde erişilebilir olduğundan emin ol.", "low")

    # ---- skor + sonuç ------------------------------------------------------
    def result(self):
        if self.error:
            return {"ok": False, "error": self.error, "meta": self.meta}

        scored = [c for c in self.checks if c.status in ("pass", "warn", "fail")]
        max_pts = sum(W[c.impact] for c in scored) or 1
        got = 0
        for c in scored:
            if c.status == "pass":
                got += W[c.impact]
            elif c.status == "warn":
                got += W[c.impact] * 0.5
        score = round(got / max_pts * 100)

        cats = {}
        for c in self.checks:
            cats.setdefault(c.category, {"pass": 0, "warn": 0, "fail": 0, "info": 0})
            cats[c.category][c.status] += 1

        fails = sum(1 for c in scored if c.status == "fail")
        warns = sum(1 for c in scored if c.status == "warn")
        passes = sum(1 for c in scored if c.status == "pass")

        # öncelik sıralı aksiyon listesi
        order = {"fail": 0, "warn": 1, "pass": 2, "info": 3}
        imp = {"high": 0, "medium": 1, "low": 2}
        ordered = sorted(self.checks, key=lambda c: (order[c.status], imp[c.impact]))

        return {
            "ok": True,
            "score": score,
            "grade": self._grade(score),
            "summary": {"pass": passes, "warn": warns, "fail": fails,
                        "total": len(scored)},
            "categories": cats,
            "checks": [c.as_dict() for c in ordered],
            "readability": self.readability,
            "meta": self.meta,
        }

    @staticmethod
    def _grade(score):
        if score >= 90:
            return "Mükemmel"
        if score >= 75:
            return "İyi"
        if score >= 55:
            return "Orta"
        if score >= 35:
            return "Zayıf"
        return "Kritik"


def analyze(url, keyword=None):
    return SEOAnalyzer(url, keyword).run()


if __name__ == "__main__":
    import json
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    kw = sys.argv[2] if len(sys.argv) > 2 else None
    print(json.dumps(analyze(target, kw), ensure_ascii=False, indent=2))
