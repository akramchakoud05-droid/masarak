import json
import os
import re
from datetime import datetime
from urllib.parse import unquote, urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.emploi-public.ma"

# الصفحات التي نجلب منها الإعلانات (الرئيسية + لائحة المباريات)
SOURCES = [
    "https://www.emploi-public.ma/ar/",
    "https://www.emploi-public.ma/ar/قائمة-المباريات",
    "https://www.emploi-public.ma/fr/",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "ar,fr;q=0.9,en;q=0.8",
}

# روابط تفاصيل المباراة تكون هكذا: /ar/تفاصيل/المباريات/<uuid>
DETAIL_MARKER = "/تفاصيل/المباريات/"


ORG_WORDS = ("جامعة", "وزارة", "إقليم", "جماعة", "عمالة", "الوكالة", "المديرية", "المكتب",
             "المجلس", "الأكاديمية", "المركز", "المؤسسة", "المعهد", "جهة", "المحكمة", "الغرفة",
             "المستشفى", "المدرسة", "المندوبية", "الصندوق", "الشركة", "الجهة")


# بداية الجزء "غير العنوان": عدد المناصب، أو "الإعلان"، أو "آخر أجل"
TAIL_RE = re.compile(r"(?:^|\s+)(?:الإعلان\s*)?\d+\s+(?:منصب|مناصب)|(?:^|\s+)آخر أجل|(?:^|\s+)الإعلان\b")


def split_title(text):
    """يفصل العنوان عن الباقي: مع تكرار العنوان أو بدونه."""
    words = text.split()
    # الحالة 1: العنوان مكرر مرتين
    for n in range(1, len(words) // 2 + 1):
        if words[:n] == words[n:2 * n]:
            return " ".join(words[:n]), " ".join(words[2 * n:])
    # الحالة 2: بدون تكرار -> نقطع عند أول مؤشر ثم نفصل الجهة بكلمة مفتاحية
    m = TAIL_RE.search(text)
    head = text[:m.start()] if m else text
    tail = text[m.start():] if m else ""
    hw = head.split()
    cut = next((i for i, w in enumerate(hw) if i >= 2 and w.startswith(ORG_WORDS)), len(hw))
    return " ".join(hw[:cut]), (" ".join(hw[cut:]) + " " + tail).strip()


AR_MONTHS = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "ماي": 5, "مايو": 5,
             "يونيو": 6, "يوليوز": 7, "يوليو": 7, "غشت": 8, "أغسطس": 8, "شتنبر": 9, "سبتمبر": 9,
             "أكتوبر": 10, "اكتوبر": 10, "نونبر": 11, "نوفمبر": 11, "دجنبر": 12, "ديسمبر": 12}


def is_expired(deadline_text):
    """True فقط إذا فهمنا التاريخ وكان قبل اليوم. وإلا نُبقي الإعلان."""
    m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{4})", deadline_text or "")
    if not m or m.group(2) not in AR_MONTHS:
        return False
    try:
        return datetime(int(m.group(3)), AR_MONTHS[m.group(2)], int(m.group(1))).date() < datetime.now().date()
    except ValueError:
        return False


def parse_link(link):
    href = link["href"].strip()
    dec = unquote(href).lower()
    if "play.google.com" in dec or "app store" in dec:
        return None
    if not any(m in dec for m in (DETAIL_MARKER, "/details/", "/detail/", "/تفاصيل/")):
        return None

    text = " ".join(link.get_text(" ").split())
    title, rest = split_title(text)
    if len(title) < 5:
        return None

    # التواريخ تُستخرج من كامل النص (لا تتأثر بطريقة فصل العنوان)
    m = re.search(r"آخر أجل لإيداع ملفات الترشيح\s*:\s*(.+?)(?:\s+تاريخ إجراء المباراة|$)", text)
    deadline = m.group(1).strip() if m else "راجع نص الإعلان"
    m = re.search(r"تاريخ إجراء المباراة\s*:\s*(.+)$", text)
    exam_date = m.group(1).strip() if m else ""
    m = re.search(r"الإعلان\s*(\d+)\s*(?:منصب|مناصب)", text)
    positions = m.group(1) if m else ""

    org = TAIL_RE.split(rest, maxsplit=1)[0].strip()
    org = re.sub(r"^.*?متبق\w*\s*", "", org).strip()  # حذف "2 أيام متبقية"
    org = org or "الوظيفة العمومية - المملكة المغربية"

    full_url = urljoin(BASE, href)
    job_id = unquote(full_url).rstrip("/").split("/")[-1][:12]

    desc_lines = [f"مباراة منشورة ببوابة التشغيل العمومي:\n{title}", f"الجهة المنظمة: {org}"]
    if positions:
        desc_lines.append(f"عدد المناصب: {positions}")
    desc_lines.append(f"آخر أجل لإيداع الترشيحات: {deadline}")
    if exam_date:
        desc_lines.append(f"تاريخ إجراء المباراة: {exam_date}")
    desc_lines.append("\nاضغط على زر الانتقال للإعلان الرسمي للاطلاع على قرار المباراة والوثائق المطلوبة.")

    return {
        "id": job_id,
        "title": title,
        "org": org,
        "category": "public",
        "categoryLabel": "الوظيفة العمومية",
        "deadline": deadline,
        "diploma": "حسب شروط المباراة",
        "city": "مختلف جهات المملكة",
        "url": full_url,
        "desc": "\n".join(desc_lines),
    }


def parse_html(html):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for link in soup.find_all("a", href=True):
        job = parse_link(link)
        if job and not is_expired(job["deadline"]):
            out.append(job)
    return out


def scrape_emploi_public():
    jobs, seen = [], set()
    for url in SOURCES:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.encoding = "utf-8"
            print(f"[{r.status_code}] {url} | حجم الصفحة: {len(r.text)} حرف")
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
            all_links = soup.find_all("a", href=True)
            print(f"   عدد الروابط في الصفحة: {len(all_links)}")
            found = parse_html(r.text)
            print(f"   روابط المباريات المطابقة: {len(found)}")
            if not found:
                for a in all_links[:15]:
                    print("   رابط:", unquote(a["href"])[:90])
                with open("debug.html", "w", encoding="utf-8") as f:
                    f.write(r.text)
                print("   تم حفظ الصفحة في debug.html للفحص")
            for job in found:
                if job["url"] not in seen:
                    seen.add(job["url"])
                    jobs.append(job)
            print(f"{url} -> {len(jobs)} مباراة حتى الآن")
        except (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError) as e:
            print(f"تعذر الاتصال بـ emploi-public.ma (غالباً يحجب خوادم GitHub): {type(e).__name__}")
            break   # لا فائدة من تجربة بقية الروابط
        except Exception as e:
            print(f"تعذر جلب {url}: {e}")
    return jobs[:60]


# ======================= القطاع الخاص: Rekrute.com =======================
REKRUTE_BASE = "https://www.rekrute.com"
REKRUTE_SOURCES = [
    "https://www.rekrute.com/fr/offres.html?s=3&p=1&o=1&positionId%5B0%5D=12",  # تسيير/محاسبة/مالية (50 إعلان)
    "https://www.rekrute.com/offres-emploi-maroc.html",                         # أحدث عروض المغرب
]


def _find(pattern, text, default=""):
    m = re.search(pattern, text)
    return m.group(1).strip() if m else default


def parse_rekrute(html):
    soup = BeautifulSoup(html, "html.parser")
    today = datetime.now().date()
    out = []
    for a in soup.select("h2 a[href]"):
        href = a["href"].strip()
        if "offre-emploi-" not in href:
            continue
        raw = " ".join(a.get_text(" ").split())
        if "|" not in raw:
            continue
        title, city = [x.strip() for x in raw.rsplit("|", 1)]
        if "(Maroc)" not in city:      # نتجاهل عروض تونس/الجزائر...
            continue

        li = a.find_parent("li")
        block = " ".join(li.get_text(" ").split()) if li else raw

        # آخر أجل = نهاية مدة النشر
        m = re.search(r"Publication\s*:\s*du\s*(\d{2}/\d{2}/\d{4})\s*au\s*(\d{2}/\d{2}/\d{4})", block)
        deadline = "راجع نص الإعلان"
        if m:
            deadline = m.group(2)
            try:
                if datetime.strptime(deadline, "%d/%m/%Y").date() < today:
                    continue           # عرض منتهي
            except ValueError:
                pass

        img = li.find("img", alt=True) if li else None
        org = (img["alt"].strip() if img else "")
        if org.lower() in ("", "confidentiel"):
            org = "شركة (هوية سرية)"

        study = _find(r"Niveau d.étude demandé\s*:\s*(.+?)\s*Type de contrat", block, "حسب العرض")
        exp = _find(r"Expérience requise\s*:\s*(.+?)\s*Niveau d.étude", block)
        contract = _find(r"Type de contrat proposé\s*:\s*(.+?)\s*-\s*Télétravail", block)
        positions = _find(r"Postes proposés\s*:\s*(\d+)", block)
        summary = block.split(raw, 1)[-1].split("Publication")[0].strip()
        summary = re.sub(r"^\d+\s*", "", summary)

        lines = [f"عرض شغل بالقطاع الخاص (Rekrute):\n{title}", f"الشركة: {org}", f"المدينة: {city}"]
        if contract:
            lines.append(f"نوع العقد: {contract}")
        if exp:
            lines.append(f"الخبرة المطلوبة: {exp}")
        lines.append(f"المستوى الدراسي: {study}")
        if positions:
            lines.append(f"عدد المناصب: {positions}")
        lines.append(f"آخر أجل: {deadline}")
        if summary:
            lines.append(f"\n{summary}")
        lines.append("\nاضغط على زر الانتقال للإعلان الرسمي للتقديم عبر Rekrute.")

        out.append({
            "id": "rk" + _find(r"-(\d+)\.html", href, title[:8]),
            "title": title,
            "org": org,
            "category": "private",
            "categoryLabel": "القطاع الخاص",
            "deadline": deadline,
            "diploma": study,
            "city": city,
            "url": urljoin(REKRUTE_BASE, href),
            "desc": "\n".join(lines),
        })
    return out


def scrape_rekrute():
    jobs, seen = [], set()
    for url in REKRUTE_SOURCES:
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.encoding = "utf-8"
            print(f"[{r.status_code}] {url} | {len(r.text)} حرف")
            r.raise_for_status()
            found = parse_rekrute(r.text)
            print(f"   عروض مطابقة: {len(found)}")
            for j in found:
                if j["id"] not in seen:
                    seen.add(j["id"])
                    jobs.append(j)
        except Exception as e:
            print(f"تعذر جلب {url}: {e}")
    return jobs[:40]


def load_old_jobs():
    try:
        with open("jobs.json", encoding="utf-8") as f:
            return json.load(f).get("jobs", [])
    except Exception:
        return []


def main():
    print("بدء عملية جلب الإعلانات...")
    old = load_old_jobs()
    public = scrape_emploi_public()
    private = scrape_rekrute()

    # إن فشل مصدر ما، نُبقي إعلاناته القديمة بدل أن تختفي
    if not public:
        public = [j for j in old if j.get("category") == "public"
                  and "play.google" not in j.get("url", "")
                  and not is_expired(j.get("deadline", ""))]
        print(f"لا مباريات جديدة، الإبقاء على {len(public)} قديمة")
    if not private:
        private = [j for j in old if j.get("category") == "private" and not j.get("id", "").startswith("manual")]
        print(f"لا عروض خاصة جديدة، الإبقاء على {len(private)} قديمة")

    all_jobs = public + private
    if all_jobs:
        data = {
            "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "total": len(all_jobs),
            "jobs": all_jobs,
        }
        with open("jobs.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"تم تحديث jobs.json: {len(public)} مباراة عمومية + {len(private)} عرض خاص")
    else:
        print("لم يتم جلب أي إعلان، تم الإبقاء على الملف السابق.")


if __name__ == "__main__":
    main()
