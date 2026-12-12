from ..page import clean, text

HOST = "bank.vooqqqm.com"


def parse(page):
    for li in page.cards("ul.activity-directory li.detail-section"):
        a = li.select_one("h2 a[href]")
        times = [t["datetime"] for t in li.select("time[datetime]")]
        labels = text(li, ".seo-card-meta").split("·")
        page.add(
            a,
            a and a["href"],
            clean(li),
            benefit=text(li, "p strong"),
            conditions=text(li, "p"),
            start=times[0] if len(times) == 2 else "",
            end=times[-1] if len(times) == 2 else "",
            bank=labels[0].strip(),
            region=labels[1].strip() if len(labels) > 1 else "",
        )
        if len(page.rows) >= page.limit:
            break
