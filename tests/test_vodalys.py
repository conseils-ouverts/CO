"""Vidéos Vodalys : archives, descripteur de séance, listes HLS."""

from datetime import date

from traitement.sources import vodalys as v

ARCHIVES = """
<a href="https://data.vodalys.com/lille/2336043_6afed6ba5c1af" class="stretched-link" title="Conseil municipal 18 D&#xE9;cembre 2026"></a>
<a href="https://data.vodalys.com/nantes/2284569_6a2aaa977a846" class="stretched-link" title="Conseil Municipal de Nantes du 20/06/2025"></a>
<a href="https://data.vodalys.com/lille/2100000_aaaa" class="stretched-link" title="Conseil du vendredi 6 decembre 2024"></a>
<a href="https://data.vodalys.com/lille/2100001_bbbb" class="stretched-link" title="Bande-annonce"></a>
"""

DATA = """<?xml version="1.0"?>
<data id="2339072" mediatitle="Conseil Municipal de Nantes du Vendredi 04 D&#xE9;cembre 2026">
  <chapters>
    <chapter id="11" label="1 - Approbation du Proc&#xE8;s-Verbal - ROLLAND"/>
    <chapter id="12" label="3 - Vote du budget primitif 2027 - BERTU"/>
  </chapters>
<files>
<file id="1" title="live" url="https://stream.vodalys.com/plenaries/Streamnantes/playlist.m3u8?DVR"/>
<file id="3" title="vod" url=" https://stream.vodalys.com/vodevent/definst/nantes/conseil_1.mp4/playlist.m3u8"/>
</files></data>"""

PLAYER = '<player><synchro id="900" timecode="0"/><synchro id="12" timecode="1243736"/><synchro id="11" timecode="1224224"/></player>'


def test_archives():
    s = v.lire_archives("lille", ARCHIVES)
    assert [(x.uid, x.date) for x in s] == [("2336043_6afed6ba5c1af", date(2026, 12, 18)),
                                            ("2100000_aaaa", date(2024, 12, 6))]
    assert v.date_titre("Conseil Municipal de Nantes du 20/06/2025") == date(2025, 6, 20)
    assert s[0].video_id == "vodalys-lille-2336043_6afed6ba5c1af"
    assert v.page(s[0].video_id) == "https://data.vodalys.com/lille/2336043_6afed6ba5c1af/"


def test_descripteur():
    d = v.lire_descripteur(DATA, PLAYER)
    assert d["flux"] == "https://stream.vodalys.com/vodevent/definst/nantes/conseil_1.mp4/playlist.m3u8"
    assert d["titre"].endswith("04 Décembre 2026")
    assert d["chapitres"] == [{"debut_s": 1224.224, "titre": "1 - Approbation du Procès-Verbal - ROLLAND"},
                              {"debut_s": 1243.736, "titre": "3 - Vote du budget primitif 2027 - BERTU"}]


def test_variantes():
    maitre = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="AUDIO",NAME="audio_0.m3u8",URI="audio_0.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=12284966,RESOLUTION=1920x1080,AUDIO="AUDIO"
video_0.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2300852,RESOLUTION=640x360,AUDIO="AUDIO"
video_1.m3u8"""
    audio, variantes = v._variantes(maitre, "https://nstock.yuca.tv/public/x/index.m3u8")
    assert audio == "https://nstock.yuca.tv/public/x/audio_0.m3u8"
    assert variantes == ["https://nstock.yuca.tv/public/x/video_1.m3u8", "https://nstock.yuca.tv/public/x/video_0.m3u8"]
