"""Small HTTP API + one-page web UI. Standard library only (no install step).

Concurrency: the dataset is loaded once and never mutated; every request builds its
own immutable Requirement and calls pure functions. There is no per-user state on the
server, so many buyers at once cannot interfere, and "changing your mind" simply means
sending the new requirement (optionally with the previous one, to get a diff).
Errors never leak stack traces: bad input -> 422 with fix hints; bug -> 500 + error id.
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, vocab
from .active import ActiveBook
from .contention import match_many
from .data import Dataset, load_dataset
from .engine import diff, match
from .intake import make_client, narrate, understand
from .models import InvalidRequirement, Requirement

MAX_BODY = 64 * 1024

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Veridia manufacturer match</title>
<style>:root{color-scheme:light dark;--a:#0b5fff}body{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:0 auto;padding:16px}
textarea{width:100%;min-height:84px;font:inherit;padding:8px;box-sizing:border-box}button{font:inherit;padding:8px 16px;background:var(--a);color:#fff;border:0;border-radius:6px;cursor:pointer}
.card{border:1px solid #8884;border-radius:8px;padding:12px;margin:12px 0}.warn{color:#b45309}.small{font-size:13px;opacity:.8}
table{border-collapse:collapse;width:100%}td,th{padding:4px 8px;border-bottom:1px solid #8883;text-align:left;font-size:14px}</style>
<h1>Find manufacturers</h1>
<p>Describe what you need in plain English. Edit the text and press the button again to change your requirement; you will see what changed.</p>
<textarea id=t aria-label="Your requirement">About 3,000 aluminium CNC machined parts a month, ISO 9001 certified, delivered within 6 weeks</textarea>
<p><button id=go>Find manufacturers</button> <span id=st class=small></span></p>
<div id=out></div>
<script>
let prev=null;const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
$('go').onclick=async()=>{
  $('st').textContent='Searching...';
  const r=await fetch('/ask',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({text:$('t').value,previous:prev})});
  const j=await r.json();$('st').textContent='';
  if(!r.ok){$('out').innerHTML='<div class=card><b>Please fix:</b><ul>'+(j.issues||[{field:'',problem:j.error,hint:''}]).map(i=>'<li>'+esc(i.field)+': '+esc(i.problem)+' <i>'+esc(i.hint||'')+'</i></li>').join('')+'</ul></div>';return}
  prev=j.requirement;const R=j.result;let h='<div class=card>'+j.interpretation.map(esc).join('<br>')+'<p><b>'+esc(j.narrative.text)+'</b></p></div>';
  if(j.diff&&(j.diff.added.length||j.diff.removed.length||j.diff.moved.length||Object.keys(j.diff.requirement_changes).length))h+='<div class=card><b>What changed</b><br>'+Object.entries(j.diff.requirement_changes).map(([k,v])=>esc(k)+': '+esc(JSON.stringify(v[0]))+' &rarr; '+esc(JSON.stringify(v[1]))).join('<br>')+'<br>Matches: '+j.diff.total_matching.join(' &rarr; ')+'; '+j.diff.added.length+' added, '+j.diff.removed.length+' removed</div>';
  R.matches.forEach(m=>{h+='<div class=card><b>#'+m.rank+' '+esc(m.name)+'</b> <span class=small>'+esc(m.location)+' &middot; '+esc(m.id)+' &middot; score '+m.score+'/100</span><ul>'+m.why.map(w=>'<li>'+esc(w)+'</li>').join('')+'</ul>'+m.warnings.map(w=>'<div class=warn>&#9888; '+esc(w)+'</div>').join('')+'</div>'});
  h+='<div class=card><b>How the list was narrowed</b><table>'+R.funnel.map(f=>'<tr><td>'+esc(f.stage)+'</td></tr>').join('')+'</table>'+R.suggestions.map(s=>'<p>'+esc(s)+'</p>').join('')+'</div>';
  $('out').innerHTML=h};
</script>"""


def make_handler(ds: Dataset, client, book: ActiveBook | None = None):
    book = book if book is not None else ActiveBook()
    class Handler(BaseHTTPRequestHandler):
        server_version = "VeridiaMatch/" + config.ENGINE_VERSION

        def log_message(self, fmt, *args):  # one structured line per request, to stderr
            pass

        def _send(self, status: int, body, ctype="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            self._status = status

        def _body(self) -> object:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise InvalidRequirement([{"field": "(body)", "problem": f"request larger than {MAX_BODY} bytes", "hint": "send less data"}])
            try:
                return json.loads(self.rfile.read(n) or b"null")
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise InvalidRequirement([{"field": "(body)", "problem": "body is not valid JSON", "hint": "send application/json"}])

        def _route(self, method: str):
            if method == "GET" and self.path == "/":
                return self._send(200, PAGE, "text/html")
            if method == "GET" and self.path == "/health":
                return self._send(200, {"status": "ok", "manufacturers": len(ds.manufacturers), "dataset": ds.sha,
                                        "engine": config.ENGINE_VERSION, "default_as_of": config.DEFAULT_AS_OF.isoformat()})
            if method == "GET" and self.path == "/vocab":
                return self._send(200, {"materials": vocab.MATERIALS, "processes": vocab.PROCESSES, "certifications": vocab.CERTIFICATIONS})
            if method == "GET" and self.path == "/quality":
                return self._send(200, ds.quality)
            if method == "GET" and self.path == "/active":
                return self._send(200, {"active_labels": book.labels(), "ttl_seconds": book.ttl})
            if method == "POST" and self.path == "/match":
                body = self._body()
                req = Requirement.from_dict(body)
                # An explicit label opts in to coordination with other live labelled requests.
                if isinstance(body, dict) and any(k in body for k in ("label", "id", "name")):
                    live = book.submit(req)
                    if len(live) > 1:
                        out = match_many(live, ds)
                        res = out["results"][req.label]
                        res["coordination"] = [c for c in out["coordination"] if req.label in c["demand_per_month"]]
                        res["provenance"]["coordinated_with"] = sorted(r.label for r in live if r.label != req.label)
                        return self._send(200, res)
                return self._send(200, match(req, ds))
            if method == "POST" and self.path == "/refine":
                body = self._body()
                if not isinstance(body, dict) or "requirement" not in body or "changes" not in body:
                    raise InvalidRequirement([{"field": "(body)", "problem": "need {requirement, changes}", "hint": "changes is the part to modify"}])
                base = Requirement.from_dict(body["requirement"])
                changes = body["changes"] if isinstance(body["changes"], dict) else {}
                new = base.replace(**changes)
                a, b = match(base, ds), match(new, ds)
                return self._send(200, {"result": b, "diff": diff(a, b)})
            if method == "POST" and self.path == "/match-many":
                body = self._body()
                if not isinstance(body, list) or not (1 <= len(body) <= 20):
                    raise InvalidRequirement([{"field": "(body)", "problem": "need a JSON list of 1-20 requirements", "hint": "each with a unique label"}])
                return self._send(200, match_many([Requirement.from_dict(x) for x in body], ds))
            if method == "POST" and self.path == "/ask":
                body = self._body()
                if not isinstance(body, dict):
                    raise InvalidRequirement([{"field": "(body)", "problem": "need {text, previous?}", "hint": "text is the buyer's message"}])
                u = understand(body.get("text"), client)
                req = u["requirement"]
                result = match(req, ds)
                payload = {"interpretation": u["interpretation"], "parsed_by": u["source"],
                           "requirement": req.canonical(), "result": result, "narrative": narrate(result, client)}
                if body.get("previous"):
                    try:
                        payload["diff"] = diff(match(Requirement.from_dict(body["previous"]), ds), result)
                    except InvalidRequirement:
                        pass
                return self._send(200, payload)
            return self._send(404, {"error": "not found", "routes": ["GET /", "GET /health", "GET /active", "GET /vocab", "GET /quality", "POST /match", "POST /refine", "POST /match-many", "POST /ask"]})

        def _handle(self, method: str):
            t0, self._status = time.perf_counter(), 500
            rid = uuid.uuid4().hex[:8]
            try:
                self._route(method)
            except InvalidRequirement as e:
                self._send(422, {"error": "invalid request", "issues": e.issues})
            except ValueError as e:
                self._send(422, {"error": "invalid request", "issues": [{"field": "(body)", "problem": str(e), "hint": ""}]})
            except Exception as e:  # a bug: log details server-side, tell the caller only the id
                sys.stderr.write(f"ERROR id={rid} {type(e).__name__}: {e}\n")
                self._send(500, {"error": "internal error", "error_id": rid})
            sys.stderr.write(f"{method} {self.path} -> {self._status} {1000 * (time.perf_counter() - t0):.1f}ms id={rid}\n")  # one write = no interleaving

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    return Handler


class _Server(ThreadingHTTPServer):
    request_queue_size = 256   # default is 5: a burst of simultaneous buyers would get "connection reset"
    daemon_threads = True


def serve(host="127.0.0.1", port=8000, ds: Dataset | None = None, client="auto", book: ActiveBook | None = None) -> ThreadingHTTPServer:
    ds = ds or load_dataset()
    client = make_client() if client == "auto" else client
    return _Server((host, port), make_handler(ds, client, book))
