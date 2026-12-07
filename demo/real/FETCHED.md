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
