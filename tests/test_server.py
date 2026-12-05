"""Test de l'API locale (sans navigateur) sur la carte fictive DEMO-IO."""
import json
import threading
import urllib.request

from wabdrawio.app.server import serve


def _call(url, path, body=None):
    req = urllib.request.Request(url + path.lstrip("/"),
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def test_insert_board_and_drc(tmp_path):
    httpd, url = serve(tmp_path / "plan.drawio", port=0, roots=["library"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        boards = _call(url, "/api/boards")
        assert [b["id"] for b in boards] == ["DEMO-IO"]
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "detailed"})
        assert r["report"]["replaced"] is False and "wab:pin:DEMO:P3:A2" in r["xml"]
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "simplified", "xml": r["xml"]})
        assert r["report"]["page"] == "Synoptique" and r["errors"] == []
    finally:
        httpd.shutdown()
