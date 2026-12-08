#!/usr/bin/env bash
# Politely save one public page or document as an offline fixture.
#
#   scripts/fetch_fixture.sh URL OUTFILE
#
# Prints one line: URL|HTTP_STATUS FINAL_URL|BYTES|FETCHED_AT_UTC|rc=CURL_EXIT ERROR
# Check the host's robots.txt first, and leave at least 10 seconds between requests.
# Files over 5 MB are refused. Nothing is sent except a GET with this user agent.
set -uo pipefail
if [ $# -ne 2 ]; then
  echo "usage: $0 URL OUTFILE" >&2
  exit 2
fi
UA="OpportunityAtlasBot/0.1 (+https://github.com/lowkeydawg-cee/Internship_basics)"
url="$1"
out="$2"
t=$(date -u +%Y-%m-%dT%H:%M:%SZ)
err=$(mktemp)
res=$(curl -A "$UA" -sS -L --proto '=https' --max-time 30 --max-filesize 5242880 \
  -o "$out" -w '%{http_code} %{url_effective}' "$url" 2>"$err")
rc=$?
size=$([ -f "$out" ] && stat -c %s "$out" || echo 0)
echo "$url|$res|$size|$t|rc=$rc $(tr '\n' ' ' <"$err")"
rm -f "$err"
