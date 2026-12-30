"""Groupes officiels des collectivités autres que la Métropole de Lyon."""

from traitement import groupes_officiels as go
from traitement.outils import collectivites, db


def test_referentiel_complet():
    ref = go.referentiel()
    for c in ("ville-lyon", "ville-nantes", "metropole-nantes", "ville-lille", "metropole-lille",
              "ville-toulouse", "metropole-toulouse"):
        assert [m["periode"] for m in ref[c]] == ["2020-2026", "2026-2032"], c
        for m in ref[c]:
            assert m["groupes"] and len(set(m["groupes"])) == len(m["groupes"]), c
            assert not any(g.lower().startswith(("groupe", "les élus")) for g in m["groupes"]), c


def test_chargement(tmp_path):
    conn = db.connect(tmp_path / "t.sqlite")
    collectivites.charger(conn)
    c = collectivites.par_slug("ville-lille")
    go.charger(conn, c)
    ids = conn.execute("SELECT id FROM groupe_politique ORDER BY id").fetchall()
    assert go.charger(conn, c)["groupes_retires"] == 0
    assert conn.execute("SELECT id FROM groupe_politique ORDER BY id").fetchall() == ids
    m = conn.execute("SELECT periode, installation, fin, president FROM mandat WHERE collectivite_id = ? "
                     "ORDER BY installation", (c.id,)).fetchall()
    assert [tuple(r) for r in m] == [("2020-2026", "2020-07-03", "2026-03-27", "Martine Aubry"),
                                     ("2026-2032", "2026-03-27", None, "Arnaud Deslandes")]
    assert "metropole-lyon" in go.sans_groupes(conn) and "ville-lille" not in go.sans_groupes(conn)
