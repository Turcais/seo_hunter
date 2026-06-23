# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · Tüm-Site Tarayıcı
Bir başlangıç URL'sinden BFS ile siteyi gezer, her sayfayı SEO motoruyla
denetler, kırık linkleri yakalar ve site geneli bulgularını toplar
(yinelenen başlık/açıklama, ince içerik, noindex sayfalar, öksüz sayfalar).

crawl() bir jeneratördür: canlı ilerleme olayları üretir (SSE için ideal).
Son olay {"type":"done","report":{...}} tam raporu taşır.
"""
import re
import time
from collections import deque, defaultdict
from urllib.parse import urlparse, urljoin, urldefrag

import requests
from bs4 import BeautifulSoup

from seo_analyzer import SEOAnalyzer, UA

SKIP_EXT = re.compile(
    r"\.(jpg|jpeg|png|gif|webp|svg|ico|css|js|pdf|zip|rar|gz|mp4|mp3|avi|mov|"
    r"woff2?|ttf|eot|xml|json|doc|docx|xls|xlsx|ppt|pptx|csv)(\?|$)", re.I)


class SiteCrawler:
    def __init__(self, start_url, max_pages=40, max_depth=3, keyword=None,
                 same_host=True, delay=0.25, check_links=True, timeout=15):
        self.start_url = start_url.strip()
        self.max_pages = max(1, min(int(max_pages), 200))
        self.max_depth = max(0, min(int(max_depth), 6))
        self.keyword = (keyword or "").strip() or None
        self.same_host = same_host
        self.delay = max(0.0, float(delay))
        self.check_links = check_links
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA

    # ---- url yardımcıları --------------------------------------------------
    def _norm(self, u):
        if not re.match(r"^https?://", u, re.I):
            u = "https://" + u
        u, _ = urldefrag(u)              # #fragment at
        return u.rstrip("/") or u

    def _same_site(self, host):
        return host == self.base_host or host == "www." + self.base_host \
            or "www." + host == self.base_host

    def _crawlable(self, url):
        if SKIP_EXT.search(url):
            return False
        if url.startswith(("mailto:", "tel:", "javascript:", "data:")):
            return False
        return True

    # ---- ana tarama (jeneratör) -------------------------------------------
    def crawl(self):
        start = self._norm(self.start_url)
        self.base_host = urlparse(start).netloc
        yield {"type": "start", "host": self.base_host,
               "max_pages": self.max_pages, "max_depth": self.max_depth}

        queue = deque([(start, 0)])
        visited = set()
        pages = []                          # her sayfanın kaydı
        link_status = {}                    # url -> http durum (kırık link için)
        link_sources = defaultdict(set)     # hedef url -> kaynak sayfalar
        all_internal = set()                # keşfedilen tüm iç linkler

        while queue and len(pages) < self.max_pages:
            url, depth = queue.popleft()
            nu = self._norm(url)
            if nu in visited:
                continue
            visited.add(nu)

            t0 = time.time()
            try:
                resp = self.session.get(nu, timeout=self.timeout, allow_redirects=True)
                elapsed = round((time.time() - t0) * 1000)
            except Exception as e:
                link_status[nu] = "ERR"
                pages.append({"url": nu, "depth": depth, "status": "ERR",
                              "score": 0, "title": "", "desc": "", "h1": "",
                              "wc": 0, "noindex": False, "redirected": False,
                              "error": str(e)[:80]})
                yield {"type": "page", "index": len(pages), "url": nu,
                       "depth": depth, "status": "ERR", "score": 0, "title": "(hata)"}
                continue

            status = resp.status_code
            link_status[self._norm(resp.url)] = status
            link_status[nu] = status
            ctype = resp.headers.get("Content-Type", "")
            is_html = "html" in ctype.lower()

            soup = BeautifulSoup(resp.text, "lxml") if is_html else None

            # per-page kayıt + skor
            rec = {"url": self._norm(resp.url), "depth": depth, "status": status,
                   "redirected": len(resp.history) > 0, "error": None}
            if soup is not None:
                rec.update(self._extract(soup))
                analyzer = SEOAnalyzer(resp.url, self.keyword)
                report = analyzer.analyze_prefetched(resp, elapsed, check_site_files=False)
                rec["score"] = report["score"] if report.get("ok") else 0
                rec["fail"] = report.get("summary", {}).get("fail", 0) if report.get("ok") else 0
                rec["warn"] = report.get("summary", {}).get("warn", 0) if report.get("ok") else 0

                # iç linkleri çıkar + kuyruğa al
                for href in self._links(soup, resp.url):
                    all_internal.add(href)
                    link_sources[href].add(rec["url"])
                    if depth < self.max_depth and href not in visited:
                        queue.append((href, depth + 1))
            else:
                rec.update({"title": "", "desc": "", "h1": "", "wc": 0,
                            "noindex": False, "score": 0, "fail": 0, "warn": 0})

            pages.append(rec)
            yield {"type": "page", "index": len(pages), "url": rec["url"],
                   "depth": depth, "status": status, "score": rec.get("score", 0),
                   "title": (rec.get("title") or "(başlıksız)")[:70],
                   "queued": len(queue), "crawled": len(pages)}

            if self.delay:
                time.sleep(self.delay)

        # kırık link denetimi (bütçeli)
        broken = []
        if self.check_links:
            yield {"type": "phase", "phase": "links",
                   "msg": "İç linklerin durumu denetleniyor…"}
            to_check = [u for u in all_internal if u not in link_status][:150]
            for i, u in enumerate(to_check):
                st = self._head_status(u)
                link_status[u] = st
                if isinstance(st, int) and st >= 400:
                    broken.append({"url": u, "status": st,
                                   "sources": list(link_sources.get(u, []))[:3]})
                elif st == "ERR":
                    broken.append({"url": u, "status": "ERR",
                                   "sources": list(link_sources.get(u, []))[:3]})
                if i % 10 == 0:
                    yield {"type": "phase", "phase": "links",
                           "msg": f"Link denetimi {i+1}/{len(to_check)}…"}
            # zaten gezilen kırıklar
            for u, st in link_status.items():
                if isinstance(st, int) and st >= 400 and not any(b["url"] == u for b in broken):
                    broken.append({"url": u, "status": st,
                                   "sources": list(link_sources.get(u, []))[:3]})

        # öksüz (orphan) tespiti — sitemap ile karşılaştır
        yield {"type": "phase", "phase": "sitemap", "msg": "Sitemap karşılaştırılıyor…"}
        sitemap_urls = self._fetch_sitemap()
        crawled_set = {p["url"] for p in pages}
        orphans = [u for u in sitemap_urls
                   if self._norm(u) not in crawled_set
                   and self._norm(u) not in all_internal][:50]

        report = self._aggregate(pages, broken, orphans, sitemap_urls)
        yield {"type": "done", "report": report}

    # ---- per-page çıkarım --------------------------------------------------
    def _extract(self, soup):
        title = soup.title.get_text(strip=True) if soup.title else ""
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        desc = (md.get("content") or "").strip() if md else ""
        h1 = soup.find("h1")
        h1t = h1.get_text(strip=True) if h1 else ""
        mr = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
        noindex = "noindex" in (mr.get("content", "").lower() if mr else "")
        for s in soup(["script", "style", "noscript"]):
            s.decompose()
        wc = len(re.findall(r"\b[\wçğıöşüÇĞİÖŞÜ]+\b",
                            soup.get_text(separator=" ", strip=True)))
        return {"title": title, "desc": desc, "h1": h1t, "wc": wc, "noindex": noindex}

    def _links(self, soup, base):
        out = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href:
                continue
            full = self._norm(urljoin(base, href))
            if not full.startswith("http"):
                continue
            host = urlparse(full).netloc
            if self.same_host and not self._same_site(host):
                continue
            if not self._crawlable(full):
                continue
            out.add(full)
        return out

    def _head_status(self, url):
        try:
            r = self.session.head(url, timeout=10, allow_redirects=True)
            if r.status_code >= 400:   # bazı sunucu HEAD'i reddeder, GET dene
                r = self.session.get(url, timeout=10, allow_redirects=True, stream=True)
            return r.status_code
        except Exception:
            return "ERR"

    def _fetch_sitemap(self):
        urls = []
        root = f"https://{self.base_host}"
        try:
            r = self.session.get(root + "/sitemap.xml", timeout=10)
            if r.status_code == 200:
                locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", r.text)
                # sitemap index ise alt sitemap'lerden ilk birkaçını aç
                if "<sitemapindex" in r.text:
                    for sm in locs[:3]:
                        try:
                            rr = self.session.get(sm.strip(), timeout=10)
                            urls += re.findall(r"<loc>\s*([^<]+?)\s*</loc>", rr.text)
                        except Exception:
                            pass
                else:
                    urls = locs
        except Exception:
            pass
        return [u.strip() for u in urls]

    # ---- site geneli toplama ----------------------------------------------
    def _aggregate(self, pages, broken, orphans, sitemap_urls):
        ok_pages = [p for p in pages if p["status"] == 200 and not p.get("error")]
        scores = [p["score"] for p in ok_pages if p.get("score")]
        site_score = round(sum(scores) / len(scores)) if scores else 0

        issues = []

        def dup(field, label, fix):
            groups = defaultdict(list)
            for p in ok_pages:
                v = (p.get(field) or "").strip()
                if v:
                    groups[v].append(p["url"])
            dups = {k: v for k, v in groups.items() if len(v) > 1}
            if dups:
                total = sum(len(v) for v in dups.values())
                issues.append({
                    "id": "dup_" + field, "title": label, "severity": "fail",
                    "count": total,
                    "detail": f"{len(dups)} farklı değer {total} sayfada tekrar ediyor.",
                    "fix": fix,
                    "samples": [{"value": k[:80], "urls": v[:4]}
                                for k, v in list(dups.items())[:5]],
                })

        dup("title", "Yinelenen başlık (title)",
            "Her sayfaya benzersiz, içeriğe özgü <title> ver. Şablon başlıkları sayfa bazında farklılaştır.")
        dup("desc", "Yinelenen meta açıklama",
            "Her sayfaya benzersiz meta açıklama yaz; aynı açıklamayı kopyalama.")
        dup("h1", "Yinelenen H1",
            "Her sayfanın H1'i o sayfaya özgü olmalı.")

        def missing(field, label, fix, sev="warn"):
            ms = [p["url"] for p in ok_pages if not (p.get(field) or "").strip()]
            if ms:
                issues.append({"id": "miss_" + field, "title": label, "severity": sev,
                               "count": len(ms), "detail": f"{len(ms)} sayfada eksik.",
                               "fix": fix, "samples": [{"value": "", "urls": ms[:8]}]})

        missing("title", "Başlık eksik sayfalar",
                "Başlıksız sayfalara hedef kelime içeren <title> ekle.", "fail")
        missing("desc", "Meta açıklama eksik sayfalar",
                "Açıklamasız sayfalara 120-160 karakter meta açıklama ekle.")
        missing("h1", "H1 eksik sayfalar",
                "H1'siz sayfalara tek ve net bir H1 ekle.")

        thin = [p["url"] for p in ok_pages if 0 < p.get("wc", 0) < 300]
        if thin:
            issues.append({"id": "thin", "title": "İnce içerikli sayfalar", "severity": "warn",
                           "count": len(thin), "detail": f"{len(thin)} sayfada 300 kelimeden az içerik.",
                           "fix": "Bu sayfaları özgün, derinlikli içerikle 300+ kelimeye çıkar.",
                           "samples": [{"value": "", "urls": thin[:8]}]})

        noidx = [p["url"] for p in ok_pages if p.get("noindex")]
        if noidx:
            issues.append({"id": "noindex", "title": "noindex işaretli sayfalar", "severity": "warn",
                           "count": len(noidx), "detail": f"{len(noidx)} sayfa indekslemeye kapalı.",
                           "fix": "İndekslenmesi gereken sayfalardan noindex'i kaldır.",
                           "samples": [{"value": "", "urls": noidx[:8]}]})

        redir = [p["url"] for p in pages if p.get("redirected")]
        if redir:
            issues.append({"id": "redir", "title": "Yönlendirilen sayfalar", "severity": "warn",
                           "count": len(redir), "detail": f"{len(redir)} URL yönlendirme üzerinden ulaşıldı.",
                           "fix": "İç linkleri doğrudan nihai URL'ye ver; yönlendirme yükünü kaldır.",
                           "samples": [{"value": "", "urls": redir[:8]}]})

        if broken:
            issues.append({"id": "broken", "title": "Kırık linkler", "severity": "fail",
                           "count": len(broken),
                           "detail": f"{len(broken)} link 4xx/5xx/erişilemez döndürüyor.",
                           "fix": "Kırık linkleri düzelt veya kaldır; kaynağı silinen sayfalar için 301 kur.",
                           "samples": [{"value": f"HTTP {b['status']} · {b['url'][:70]}",
                                        "urls": b["sources"]} for b in broken[:8]]})

        if orphans:
            issues.append({"id": "orphan", "title": "Öksüz (orphan) sayfalar", "severity": "warn",
                           "count": len(orphans),
                           "detail": f"Sitemap'te olan ama hiçbir iç linkle ulaşılamayan {len(orphans)} sayfa.",
                           "fix": "Bu sayfalara ilgili içeriklerden iç link ver ki tarayıcı ulaşabilsin.",
                           "samples": [{"value": "", "urls": orphans[:8]}]})

        sev_order = {"fail": 0, "warn": 1}
        issues.sort(key=lambda x: (sev_order.get(x["severity"], 2), -x["count"]))

        # dağılım
        dist = {"good": len([s for s in scores if s >= 75]),
                "mid": len([s for s in scores if 50 <= s < 75]),
                "poor": len([s for s in scores if s < 50])}

        return {
            "ok": True,
            "host": self.base_host,
            "site_score": site_score,
            "grade": SEOAnalyzer._grade(site_score),
            "stats": {
                "crawled": len(pages),
                "ok": len(ok_pages),
                "errors": len([p for p in pages if p["status"] == "ERR" or p.get("error")]),
                "broken_links": len(broken),
                "sitemap_count": len(sitemap_urls),
                "max_depth_reached": max((p["depth"] for p in pages), default=0),
                "site_issues": len(issues),
            },
            "distribution": dist,
            "issues": issues,
            "pages": sorted(pages, key=lambda p: p.get("score", 0)),
        }


def crawl_site(start_url, **kw):
    """Akış istemeyenler için: tüm olayları toplar, son raporu döndürür."""
    report = None
    for ev in SiteCrawler(start_url, **kw).crawl():
        if ev.get("type") == "done":
            report = ev["report"]
    return report


if __name__ == "__main__":
    import json
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://github.com"
    for ev in SiteCrawler(u, max_pages=5, max_depth=1, check_links=False).crawl():
        if ev["type"] == "done":
            print(json.dumps(ev["report"], ensure_ascii=False, indent=2)[:2000])
        else:
            print(ev.get("type"), ev.get("url", ev.get("msg", "")), ev.get("score", ""))
