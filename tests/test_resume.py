"""Étape 10 (résumé) : lecture du sort des amendements et des vœux, noms de groupes."""

from traitement.etapes import etape_10_resume as resume

GROUPES = ["Grand Cœur Lyonnais", "Les écologistes et apparentés", "Rassemblement national", "Rhône et Saône",
           "Socialiste et place publique"]


def test_sort_des_amendements():
    texte = ("DELIBERE\n1° - Sort des amendements :\nNuméro\nAuteurs\namendement n° 1\nRhône et Saône\nRejeté\n"
             "sous-amendement n° 11\nmadame la Présidente\nAdopté\namendement n° 2\nRhône et Saône \nAdopté\n"
             "3\nMétropole de Lyon - Conseil du 23 novembre 2026 - Délibération n° 2026-0238 4\nLes écologistes et apparentés\nSocialiste et Place publique\nRejeté\n2° - Approuve :\n4\nX\nRejeté\n")
    assert resume.sort_amendements(texte) == [
        "amendements de Rhône et Saône : 1 rejeté, 1 adopté",
        "sous-amendements de madame la Présidente : 1 adopté",
        "amendements de Les écologistes et apparentés et Socialiste et Place publique : 1 rejeté"]
    assert resume.sort_amendements("DELIBERE\n1° - Approuve :\n1\nX\nRejeté") == []


def test_objet_voeu():
    texte = 'Approuve le vœu présenté par le groupe Grand Cœur Lyonnais et intitulé "Projet de loi\nde finances 2027".'
    assert resume.objet_voeu(texte) == ("vœu présenté par le groupe Grand Cœur Lyonnais, approuvé, intitulé "
                                        "« Projet de loi de finances 2027 »")
    assert resume.objet_voeu("Approuve le projet.") is None


def test_groupes_deformes():
    assert resume.retablir_groupes("Je démarre par Ronson, le groupe Renaissance souhaite", GROUPES) == \
        "Je démarre par Rhône et Saône, le groupe Rhône et Saône souhaite"
    # Le parti cité dans un débat n'est pas touché ; ni rien quand le groupe n'existe pas dans ce mandat.
    assert resume.retablir_groupes("Horizons, Renaissance, entre Rhône et Saône", GROUPES) == \
        "Horizons, Renaissance, entre Rhône et Saône"
    assert resume.retablir_groupes("le groupe Ronson", ["Les écologistes"]) == "le groupe Ronson"


def test_parti_cite_a_la_place_d_un_groupe():
    assert resume.groupes_inconnus(["Les amendements de Renaissance sont rejetés."], GROUPES) == ["Renaissance"]
    assert resume.groupes_inconnus(["Le théâtre de la Renaissance est financé par Rhône et Saône."], GROUPES) == []
    assert resume.groupes_inconnus(["Renaissance vote pour."], GROUPES + ["Renaissance et apparentés"]) == []


def test_votes_annonces_avant_le_pv():
    assert resume.votes_annonces("Le groupe A s'est abstenu. Les groupes B et C ont voté pour.") == \
        "Le groupe A a annoncé son abstention. Les groupes B et C ont annoncé un vote pour."
    assert resume.votes_annonces("Le Conseil a voté pour le projet.") == "Le Conseil a voté pour le projet."


def test_unanimite_sans_malgre():
    texte = "adoptée à l'unanimité, malgré les abstentions annoncées par les groupes A et B."
    for motif, remplacement in resume.REMPLACEMENTS:
        texte = motif.sub(remplacement, texte)
    assert texte == "adoptée à l'unanimité ; des abstentions avaient été annoncées par les groupes A et B."
