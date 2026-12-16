# Home for the Security profile

## Why

Step U6 of the UX plan. The security analyst, the CISO and the risk
manager (roles `rssi` and `risk-manager`) want to know within minutes of
a CVE: are we hit, where, how badly. Home (step U5) gives them only the
starred dashboards and searches. Feed freshness is a page to visit, not
a line on the page they start from.

## What changes

- New blocks of Home for the Security profile, first on the page:
  - the line of the feeds: the date of the data of each feed that is on
    (`GET /feeds`). When a feed is late (the daily check set
    `stale_since`) or its last import failed, the line turns into a
    warning Banner that names the feed, with a link to the Feeds page;
  - "Vulnerabilities": 4 number tiles with the counts of the
    Vulnerabilities page (`GET /vulnerabilities` with its default
    filters): open vulnerabilities, items with an open vulnerability,
    known exploited, and those that reach a critical item or service.
    Each number links to the Vulnerabilities page with the filter that
    gives the same number;
  - "Business services at risk": the services that the 5 most urgent
    vulnerabilities that reach a business service put at risk
    (`GET /vulnerabilities/detail` of each), the most critical first,
    with the most urgent vulnerability of each;
  - "Open exposures over time": the chart of the Vulnerabilities page
    (`GET /vulnerabilities/trend`, 90 days), with its table of numbers.
- A "Print" button on Home when it shows these blocks; the line on top
  of the paper says who printed it and when.
- No back-end change: existing APIs only. Everything stays in the lazy
  chunk of Home; the first download does not grow.

## Not in this change

- A count of all the business services at risk: no API gives it in one
  read. The block says it is built from the most urgent vulnerabilities.
- The owner of each service, "Critical items, no owner", "Past end of
  support" and "New since your last visit" of the plan: later steps.
- Export: later (step U14 for the CVE page).
