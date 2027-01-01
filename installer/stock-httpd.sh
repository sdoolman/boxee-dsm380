#!/bin/sh
# Minimal browser HTTP control panel for Stock Boxee OS on port 2324
# Invoked via: (while true; do nc -l -p 2324 -e /data/alpine/stock-httpd.sh 2>/dev/null; sleep 1; done) &

read -r METHOD REQPATH _ || exit 0
REQPATH=$(printf '%s' "$REQPATH" | tr -d '\r')
METHOD=$(printf '%s' "$METHOD" | tr -d '\r')
while IFS= read -r HDR; do
    HDR=$(printf '%s' "$HDR" | tr -d '\r')
    [ -z "$HDR" ] && break
done

send_resp() {
    CTYPE="$1"
    BODY="$2"
    LEN=$(printf '%s' "$BODY" | wc -c | tr -d ' ')
    printf 'HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %s\r\nConnection: close\r\n\r\n%s' "$CTYPE" "$LEN" "$BODY"
}

FAVICON="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 128 128%27%3E%3Cpolygon points=%2762,10 116,34 94,116 32,108 14,42%27 fill=%27%230f172a%27 stroke=%27%2322c55e%27 stroke-width=%276%27 stroke-linejoin=%27round%27/%3E%3Cpolygon points=%2762,10 116,34 68,58 14,42%27 fill=%27%2322c55e%27/%3E%3Cpolygon points=%27116,34 94,116 54,112 68,58%27 fill=%27%2315803d%27/%3E%3Cpolyline points=%2728,92 52,58 68,78 82,62 96,92%27 fill=%27none%27 stroke=%27%23f8fafc%27 stroke-width=%277%27 stroke-linecap=%27round%27 stroke-linejoin=%27round%27/%3E%3C/svg%3E"

case "$METHOD $REQPATH" in
    "GET /status")
        DIS="no"
        [ -f /data/alpine/DISABLE ] && DIS="yes"
        send_resp "text/plain; charset=utf-8" "$(printf 'os=stock\ndisable=%s\n' "$DIS")"
        ;;
    "POST /alpine")
        send_resp "text/html; charset=utf-8" "<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><link rel=icon type=image/svg+xml href='$FAVICON'><meta http-equiv=refresh content='35;url=/'><title>Boxee Switch</title><style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:480px;margin:48px auto;padding:0 16px;text-align:center}.badge{display:inline-block;padding:4px 12px;border-radius:999px;background:#ca8a04;color:#111;font-weight:700}.spin{width:44px;height:44px;margin:24px auto;border:4px solid #2c2c2e;border-top-color:#eab308;border-radius:50%;animation:r 1s linear infinite}@keyframes r{to{transform:rotate(360deg)}}</style></head><body><span class=badge>JUMPING</span><div class=spin></div><h2>Jumping to Alpine Linux...</h2><p style='color:#a1a1aa'>Waiting for Alpine Linux to come online...</p><script>setTimeout(function p(){fetch('/status').then(r=>r.text()).then(t=>{if(t.indexOf('os=alpine')>=0)location.href='/';else setTimeout(p,2000)}).catch(()=>setTimeout(p,2000))},8000);</script></body></html>"
        sh -c 'sleep 1; sh /data/alpine/to-alpine' </dev/null >/dev/null 2>&1 &
        ;;
    *)
        HTML="<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><link rel=icon type=image/svg+xml href='$FAVICON'><title>Boxee Box — Stock OS</title><style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:480px;margin:36px auto;padding:0 16px}.hdr{display:flex;align-items:center;gap:12px;margin:8px 0}h1{font-size:1.35rem;margin:0}.badge{display:inline-block;padding:4px 12px;border-radius:999px;background:#2563eb;color:#fff;font-weight:700;font-size:.8rem}.card{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:12px;padding:18px;margin:16px 0}button{width:100%;padding:12px;margin:8px 0;border:0;border-radius:8px;font-size:1rem;font-weight:600;cursor:pointer;background:#16a34a;color:#fff}.meta{color:#a1a1aa;font-size:.9rem;line-height:1.5}</style></head><body><div class=hdr><svg width=38 height=38 viewBox='0 0 128 128' xmlns='http://www.w3.org/2000/svg'><polygon points='62,10 116,34 94,116 32,108 14,42' fill='#0f172a' stroke='#22c55e' stroke-width='5' stroke-linejoin='round'/><polygon points='62,10 116,34 68,58 14,42' fill='#22c55e' opacity='.9'/><polygon points='116,34 94,116 54,112 68,58' fill='#15803d' opacity='.9'/><polyline points='28,92 52,58 68,78 82,62 96,92' fill='none' stroke='#f8fafc' stroke-width='6' stroke-linecap='round' stroke-linejoin='round'/></svg><div><span class=badge>STOCK BOXEE OS</span><h1>Boxee Box DSM-380</h1></div></div><div class=card><div class=meta>Kernel: 2.6.28</div></div><div class=card><form method=POST action=/alpine><button type=submit>Jump to Alpine Linux</button></form></div></body></html>"
        send_resp "text/html; charset=utf-8" "$HTML"
        ;;
esac
