# Raw pages fetched for real Rwanda sources

Fetched from the maintainer's laptop with user agent
`OpportunityAtlasBot/0.1 (+https://github.com/lowkeydawg-cee/Internship_basics)`,
`curl -sS -L --max-time 30`, 10 s between requests, robots.txt fetched first per host.
These are untrusted page snapshots for offline fixtures, not authoritative data.

| File | URL | HTTP | Final URL | Bytes | Fetched (UTC) |
|---|---|---|---|---|---|
| hec_robots.txt | https://www.hec.gov.rw/robots.txt | 200 | https://www.hec.gov.rw/robots.txt | 19505 | 2026-12-07T20:47:15Z |
| mcfsp_robots.txt | https://mcfsp.ur.ac.rw/robots.txt | 404 | https://mcfsp.ur.ac.rw/robots.txt | 317 | 2026-12-07T20:47:25Z |
| internship_robots.txt | https://internship.rw/robots.txt | 200 | https://internship.rw/robots.txt | 487 | 2026-12-07T20:47:55Z |
| lmis_robots.txt | https://lmis.ippis.rw/robots.txt | 404 | https://lmis.ippis.rw/robots.txt | 179 | 2026-12-07T20:48:06Z |
| hec_scholarships.html | https://www.hec.gov.rw/updates/scholarships | 200 | https://www.hec.gov.rw/updates/scholarships | 46171 | 2026-12-07T20:48:23Z |
| hec_commonwealth_2026.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2026_COMMONWEALTH_SCHOLARSHIPS.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2026_COMMONWEALTH_SCHOLARSHIPS.pdf | 343101 | 2026-12-07T20:48:34Z |
| mcfsp_home.html | https://mcfsp.ur.ac.rw/ | 200 | https://mcfsp.ur.ac.rw/ | 81458 | 2026-12-07T20:48:44Z |
| mcfsprec_home.html | https://mcfsprecruitment.ur.ac.rw/ | 200 | https://mcfsprecruitment.ur.ac.rw/ | 11373 | 2026-12-07T20:48:55Z |
| internship_home.html | https://internship.rw/ | 200 | https://internship.rw/ | 487 | 2026-12-07T20:49:05Z |
| lmis_internship_programme.html | https://lmis.ippis.rw/programme/national-professional-internship-programme/ab5a3667-ef97-4e8f-a19a-bbf05a77b1c0/ | 200 | https://lmis.ippis.rw/programme/national-professional-internship-programme/ab5a3667-ef97-4e8f-a19a-bbf05a77b1c0/ | 76666 | 2026-12-07T20:49:15Z |
| mcfsprec_robots.txt | https://mcfsprecruitment.ur.ac.rw/robots.txt | 404 | https://mcfsprecruitment.ur.ac.rw/robots.txt | 328 | 2026-12-07T20:49:31Z |

## Notes

- **robots.txt:** hec.gov.rw has one (allows `/updates/scholarships` and `/fileadmin/user_upload/...` for `*`; blocks a long list of named bad bots, not ours). mcfsp.ur.ac.rw, mcfsprecruitment.ur.ac.rw and lmis.ippis.rw return 404 (no robots.txt, so no restrictions). internship.rw has no robots.txt: it returns the SPA shell HTML with 200 for every path.
- **mcfsprecruitment.ur.ac.rw:** the first robots.txt request failed with a transient DNS error (`curl: (6) Could not resolve host`); the home page fetch then succeeded, and robots.txt was re-fetched (404) right after.
- **internship.rw:** a client-rendered React app; the HTML is an empty `<div id="root">` shell, so real listings need the JS API or Playwright.
- **Redaction:** the live CSRF token in `lmis_internship_programme.html` was replaced with `REDACTED`. Other bytes are as served, so the Bytes column reflects the saved file.
- Nothing exceeded the 5 MB limit.

## HEC announcement PDFs (fetched 2026-12-08)

HEC's list page has titles and posting dates only; each deadline is in the linked PDF.
Fetched with `scripts/fetch_fixture.sh` (same user agent, 10 s apart). hec.gov.rw's
robots.txt allows `/fileadmin/user_upload/` for `*` (checked with Python's robotparser).
`hec_commonwealth_2026.pdf` is listed in the table above.

| File | URL | HTTP | Final URL | Bytes | Fetched (UTC) |
|---|---|---|---|---|---|
| hec_e_just_ticad9.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/African_Scholarships_for_STI__1_.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/African_Scholarships_for_STI__1_.pdf | 4474294 | 2026-12-08T06:51:11Z |
| hec_mauritius_mass_2027.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2027_EDITION_OF_THE_MAURITIUS-AFRICA_SCHOLARSHIP_SCHEME__MASS_.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2027_EDITION_OF_THE_MAURITIUS-AFRICA_SCHOLARSHIP_SCHEME__MASS_.pdf | 193745 | 2026-12-08T06:51:25Z |
| hec_china_2027.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/China__Scholarship_2027__2028.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/China__Scholarship_2027__2028.pdf | 1301201 | 2026-12-08T06:51:36Z |
| hec_inguzanyo_rp_ur_2026.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/Gusaba_inguzanyo_yo_kwiga_muri_RP_na_UR_2026-2027__1_.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/Gusaba_inguzanyo_yo_kwiga_muri_RP_na_UR_2026-2027__1_.pdf | 244589 | 2026-12-08T06:51:47Z |
| hec_study_loan_jan_2027.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/CALL_FOR_APPLICATIONS_FOR_GOVERNMENT_STUDY_LOAN_-_JANUARY_2027_INTAKE.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/CALL_FOR_APPLICATIONS_FOR_GOVERNMENT_STUDY_LOAN_-_JANUARY_2027_INTAKE.pdf | 251907 | 2026-12-08T06:51:58Z |
| hec_algeria.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/PEOPLE_S_DEMOCRATIC_REPUBLIC_OF_ALGERIA_-_RWANDA_GOVERNMENT.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/PEOPLE_S_DEMOCRATIC_REPUBLIC_OF_ALGERIA_-_RWANDA_GOVERNMENT.pdf | 265982 | 2026-12-08T06:52:08Z |
| hec_jica.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/JICA-RWANDA_GOVERNMENT_SCHOLRSHIPS.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/JICA-RWANDA_GOVERNMENT_SCHOLRSHIPS.pdf | 3683544 | 2026-12-08T06:52:20Z |
| hec_kent_state_2026.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/Call__for__Application_Kent_State_University_September_2026.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/Call__for__Application_Kent_State_University_September_2026.pdf | 373915 | 2026-12-08T06:52:34Z |
| hec_morocco.pdf | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/KINGDOM_OF_MOROCCO_-__GOVERNMENT_OF_RWANDA_SCHOLARSHIPS.pdf | 200 | https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/KINGDOM_OF_MOROCCO_-__GOVERNMENT_OF_RWANDA_SCHOLARSHIPS.pdf | 333068 | 2026-12-08T06:52:45Z |

- `hec_china_2027.pdf` and `hec_jica.pdf` are scanned images with no text layer, so no
  deadline can be read from them; Atlas says so instead of guessing.
- `hec_e_just_ticad9.pdf` (4.5 MB) is under the 5 MB fixture limit.

## 12 more real sources (fetched 2026-12-10)

Fetched from Saint's laptop with user agent `BackToItBot/0.1 (+https://github.com/lowkeydawg-cee/Internship_basics)`,
robots.txt read first for every host and obeyed, at least 10 s between requests to one host.
`mcfsp.ur.ac.rw` uses `mcfsp_home.html` from the table above (fetched 2026-12-07).

| File | URL | HTTP | Bytes | Fetched (UTC) |
|---|---|---|---|---|
| unhcr_rwanda_feed.xml | https://help.unhcr.org/rwanda/feed/ | 200 | 58214 | 2026-12-10T19:39:39Z |
| ur_backend.xml | https://www.ur.ac.rw/spip.php?page=backend | 200 | 16133 | 2026-12-10T19:39:38Z |
| ughe_careers.html | https://ughe.org/careers/ | 200 | 207546 | 2026-12-10T19:41:56Z |
| oaf_greenhouse.json | https://boards-api.greenhouse.io/v1/boards/oneacrefund/jobs?content=true | 200 | 595001 | 2026-12-11T07:28:11Z |
| zipline_greenhouse.json | https://boards-api.greenhouse.io/v1/boards/flyzipline/jobs?content=true | 200 | 3401962 | 2026-12-10T19:39:50Z |
| reliefweb_rwanda_intern.xml | https://reliefweb.int/jobs/rss.xml?search=intern&advanced-search=%28C198%29 | 200 | 9472 | 2026-12-10T19:43:21Z |
| jobinrwanda_home.html | https://www.jobinrwanda.com/ | 200 | 560337 | 2026-12-10T19:44:04Z |
| cmu_africa_mcf.html | https://africa.engineering.cmu.edu/impact/mastercard-foundation-scholars.html | 200 | 109050 | 2026-12-10T19:39:40Z |
| chevening_scholarships.html | https://www.chevening.org/scholarships/ | 200 | 105253 | 2026-12-10T19:39:47Z |
| cscuk_masters.html | https://cscuk.fcdo.gov.uk/scholarships/commonwealth-masters-scholarships/ | 200 | 233183 | 2026-12-10T19:43:21Z |
| aims_feed.xml | https://aims.ac.rw/feed/ | 200 | 57388 | 2026-12-10T19:47:24Z |

Left out after checking: api.smartrecruiters.com (robots disallows our agent), jobs.enabel.be RSS
(robots disallows), eeas.europa.eu (403), rdb.rw (TLS certificate chain fails to verify), and
JavaScript-only pages (internship.rw, bk.rw, rp.ac.rw, bnr.rw). Both job boards were checked in a browser on 2026-12-11. Zipline: zipline.com/open-roles lists the
same job ids as the `flyzipline` board, so it is marked verified. One Acre Fund: its vacancy pages embed
the `oneacrefund` board (not `oneacrefundrwanda`, which oneacrefund.org never links), so the source now
reads `oneacrefund` and is marked verified.
