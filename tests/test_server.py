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
        assert r["report"]["page"] == "Synoptique 1" and r["errors"] == []
    finally:
        httpd.shutdown()


def test_wire_workflow_endpoints(tmp_path):
    """Numéroter -> trancher un écart -> exporter, via l'API, sur DEMO-IO."""
    from wabdrawio.drawio.core import read_models
    from wabdrawio.drawio.reader import index_cells
    import xml.etree.ElementTree as ET
    from wabdrawio.drawio.core import mxfile, to_string

    httpd, url = serve(tmp_path / "plan.drawio", port=0, roots=["library"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "detailed"})
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "detailed", "instance": "DEMO2", "xml": r["xml"]})
        # un dessinateur trace un fil DIN_1 -> DIN_2 (écart de signal)
        pages = read_models(r["xml"])
        root = pages[0][1].find("root")
        e = ET.SubElement(root, "mxCell", {"id": "w1", "parent": "1", "edge": "1",
                                           "source": "wab:pin:DEMO:P3:A3", "target": "wab:pin:DEMO2:P3:B2"})
        ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
        xml = to_string(mxfile(pages))

        r = _call(url, "/api/number", {"xml": xml})
        assert len(r["numbered"]) == 1 and r["marks"] == 2
        gap = [i for i in r["issues"] if i["code"] == "ecart_signal"]
        assert gap and gap[0]["choices"] == ["DIN_1", "DIN_2"]
        assert "wab:layer:drc" in r["xml"]

        r = _call(url, "/api/signal", {"xml": r["xml"], "wire": "w1", "signal": "DIN_1"})
        assert not [i for i in r["issues"] if i["code"] == "ecart_signal"]
        assert r["wires"][0]["signal"] == "DIN_1"

        out = _call(url, "/api/export", {"xml": r["xml"]})
        assert out["path"].endswith("plan_fils.xlsx")

        cfg = _call(url, "/api/drawio-config")
        ids = [e["id"] for e in cfg["libraries"][0]["entries"]]
        assert ids == ["wabfils", "wabcartes"]
    finally:
        httpd.shutdown()
