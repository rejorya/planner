#!/usr/bin/env python3
"""يقرأ إعلانات بداية الشهور الهجرية من وكالة الأنباء العُمانية ويضيفها إلى site/hijri.txt

لا يكتب تاريخًا إلا إذا كان مذكورًا في خبر منسوب لوزارة الأوقاف والشؤون الدينية أو اللجنة الرئيسة،
وكان ضمن يومين من التاريخ المتوقع لعُمان. وإذا اختلفت الأخبار أو خالفت ما سبق تسجيله، يتوقف وينبه ولا يغيّر شيئًا.
"""
import datetime as dt, html, re, ssl, subprocess, sys, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import urlsplit

FILE = Path(__file__).resolve().parent.parent / "site" / "hijri.txt"
SOURCES = ["https://www.omannews.gov.om/rss.ona", "https://www.omannews.gov.om/topics/ar/3"]
EXPECTED = {
    "1448-7": "2026-12-11", "1448-8": "2027-01-09", "1448-9": "2027-02-08", "1448-10": "2027-03-10",
    "1448-11": "2027-04-08", "1448-12": "2027-05-08", "1449-1": "2027-06-06", "1449-2": "2027-07-05",
    "1449-3": "2027-08-04", "1449-4": "2027-09-02", "1449-5": "2027-10-02", "1449-6": "2027-10-31",
    "1449-7": "2027-11-30", "1449-8": "2027-12-29",
}
HIJRI = [r"(?:الله )?محرم", r"صفر", r"ربيع الاول", r"ربيع (?:الاخر|الثاني)", r"جمادي الاولي", r"جمادي (?:الاخره|الاخر|الثانيه)",
         r"رجب", r"شعبان", r"رمضان", r"شوال", r"ذ[ويا] القعده", r"ذ[ويا] الحجه"]
GREG = ["يناير", "فبراير", "مارس", "(?:ابريل|نيسان)", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر", "اكتوبر", "نوفمبر", "ديسمبر"]
MONTH = "(?P<hm>" + "|".join(HIJRI) + ")"
DATE = r"(?P<d>\d{1,2}) (?:من )?(?:شهر )?(?P<m>" + "|".join(GREG) + r") (?P<y>20\d\d)"


def norm(s):
    s = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", " ", s))
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    s = re.sub(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640\u200b-\u200f\u202a-\u202e\ufeff]", "", s)
    s = s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩أإآٱىةـ", "0123456789اااايه "))
    return re.sub(r"\s+", " ", s).strip()


def which(name, table):
    return next(i for i, p in enumerate(table, 1) if re.fullmatch(p, name))


def day(m):
    try:
        return dt.date(int(m["y"]), which(m["m"], GREG), int(m["d"]))
    except ValueError:
        return None


def key_for(hm, start, expected):
    for k, v in expected.items():
        if int(k.split("-")[1]) == hm and abs((dt.date.fromisoformat(v) - start).days) <= 2:
            return k


def read(text, expected=EXPECTED):
    """يعيد {(مفتاح الشهر): تاريخ بدايته} من نص خبر واحد"""
    t, out = norm(text), {}
    if not re.search(r"وزاره الاوقاف والشؤون الدينيه|اللجنه الرئيس[يه]*", t) or not re.search(r"العمانيه|سلطنه عمان", t):
        return out

    def put(name, start):
        k = start and key_for(which(name, HIJRI), start, expected)
        if k:
            out.setdefault(k, set()).add(start)

    # «غرة شهر رجب ... الموافق له 11 من ديسمبر 2026»
    for m in re.finditer(r"غره (?:شهر )?" + MONTH + r"(?P<gap>[^.]{0,75}?)الموافق(?: له| ل)?:? ?" + DATE, t):
        if not re.search(r"\bو?يوم\b|غره", m["gap"]):
            put(m["hm"], day(m))
    # «الموافق 11 ديسمبر 2026، غرة شهر رجب»
    for m in re.finditer(DATE + r" ?م?\s?[،,)]? ?(?:هو |هي )?غره (?:شهر )?" + MONTH, t):
        put(m["hm"], day(m))
    if out:
        return out
    # لا يوجد تاريخ صريح: نعتمد نتيجة التحري مساء يوم الخبر
    line = re.search(r"مسقط في (?P<d>\d{1,2}) (?P<m>" + "|".join(GREG) + r") (?P<y>20\d\d)", t)
    res = re.search(r"(?P<no>عدم |تعذر |لم )?(?:ثبوت |تثبت )?رؤيه هلال (?:شهر )?" + MONTH, t)
    if line and res and re.search(r"ثبوت|تثبت|تعذر", res[0]):
        put(res["hm"], day(line) + dt.timedelta(days=2 if res["no"] else 1))
    return out


def items(page):
    found = re.findall(r"<item\b.*?</item>", page, re.S | re.I)
    return found or re.findall(r"<article\b.*?</article>", page, re.S | re.I)


def openssl(*args, data):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True).stdout


def full_context(host, port=443, cafile=None):
    """خادم الوكالة لا يرسل الشهادة الوسيطة، فنجلبها من العنوان المذكور في شهادته.

    التحقق يبقى كاملًا: الوسيطة تكمل السلسلة فقط، ولا بد أن تنتهي السلسلة بجهة موثوقة في النظام.
    لذلك تُرفض أي شهادة موقعة ذاتيًا، ويُلغى قبول السلسلة الجزئية.
    """
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    pem = ssl.get_server_certificate((host, port), timeout=40).encode()
    for _ in range(3):
        link = re.search(r"CA Issuers - URI:(http://\S+)", openssl("x509", "-noout", "-text", data=pem).decode("utf-8", "replace"))
        if not link:
            break
        with urllib.request.urlopen(link[1], timeout=40) as r:
            raw = r.read(100_000)
        pem = raw if b"BEGIN CERTIFICATE" in raw else openssl("x509", "-inform", "DER", data=raw)
        pem = openssl("x509", data=pem)
        names = openssl("x509", "-noout", "-subject_hash", "-issuer_hash", data=pem).split()
        if names[0] == names[1]:
            break
        ctx.load_verify_locations(cadata=pem.decode())
    return ctx


def fetch(url, cafile=None):
    q = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; EA-Planner-Hijri/1.0)"})
    try:
        r = urllib.request.urlopen(q, timeout=40, context=ssl.create_default_context(cafile=cafile))
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLCertVerificationError) or e.reason.verify_code not in (20, 21):
            raise
        u = urlsplit(url)
        r = urllib.request.urlopen(q, timeout=40, context=full_context(u.hostname, u.port or 443, cafile))
    with r:
        return r.read().decode("utf-8", "replace")


def known(text):
    return dict(re.findall(r"^\s*(14\d\d-\d{1,2})\s*=\s*(20\d\d-\d\d-\d\d)", text, re.M))


def merge(pages, text, expected=EXPECTED):
    """يعيد (الأسطر الجديدة، التعارضات)"""
    got, old = {}, known(text)
    for p in pages:
        for it in items(p):
            for k, v in read(it, expected).items():
                got.setdefault(k, set()).update(v)
    new, bad = {}, []
    for k, v in got.items():
        dates = {d.isoformat() for d in v}
        if len(dates) > 1 or (k in old and old[k] not in dates):
            bad.append(f"{k}: {sorted(dates)} / المسجل: {old.get(k, 'لا شيء')}")
        elif k not in old:
            new[k] = dates.pop()
    return new, bad


def main():
    strict = "--strict" in sys.argv
    text, now = FILE.read_text("utf-8"), (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=4)).date()
    wait = [k for k, v in EXPECTED.items() if k not in known(text)
            and dt.timedelta(-9) <= now - dt.date.fromisoformat(v) <= dt.timedelta(20)]
    if not wait and "--force" not in sys.argv:
        print("لا يوجد شهر قريب ينتظر الإعلان.")
        return 0
    pages, errs = [], []
    for u in SOURCES:
        try:
            pages.append(fetch(u))
        except Exception as e:
            errs.append(f"{u}: {e}")
    print("تمت قراءة", len(pages), "من", len(SOURCES), "| عدد الأخبار:", sum(len(items(p)) for p in pages), *errs, sep="\n")
    new, bad = merge(pages, text)
    if bad:
        print("تعارض يحتاج مراجعة يدوية، ولم يتغير شيء:", *bad, sep="\n")
        return 1
    if new:
        FILE.write_text(text.rstrip("\n") + "\n" + "".join(f"{k} = {new[k]}\n" for k in sorted(new, key=lambda k: new[k])), "utf-8")
        print("أضيف:", new)
        return 0
    late = [k for k in wait if (now - dt.date.fromisoformat(EXPECTED[k])).days >= 1]
    print("لا يوجد إعلان جديد.")
    if "--force" in sys.argv and not pages:
        return 1
    return 1 if strict and (late or not pages) else 0


if __name__ == "__main__":
    sys.exit(main())
