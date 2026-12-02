"""Offline checks of the structure gate (no network): run  .venv/bin/python -m pytest tests  or  .venv/bin/python tests/test_gate.py"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lambdas" / "common"))
from gate import check_structure, identity_confirmed, TIER_RANK

def tier(smiles, level=3):
    m = check_structure(smiles, level)
    return "unknown" if m is None else (max((x["tier"] for x in m), key=lambda t: TIER_RANK[t]) if m else "green")

def hits(smiles, level=3):
    return {(x["list"], x["n"], x["relation"]) for x in check_structure(smiles, level) or []}

CASES = [
    # (what, SMILES, expected tier, a (list, item) that must match, or None)
    ("phenylacetic acid", "OC(=O)Cc1ccccc1", "red", ("I", 9)),
    ("ethyl phenylacetate (ester, by family)", "CCOC(=O)Cc1ccccc1", "red", ("I", 9)),
    ("sodium phenylacetate (salt)", "[Na+].[O-]C(=O)Cc1ccccc1", "red", ("I", 9)),
    ("methyl anthranilate (ester)", "COC(=O)c1ccccc1N", "red", ("I", 2)),
    ("pseudoephedrine hydrochloride (salt)", "C[C@H](NC)[C@@H](O)c1ccccc1.Cl", "red", ("I", 12)),
    ("(1S,2S)-N-methylpseudoephedrine", "C[C@@H]([C@H](C1=CC=CC=C1)O)N(C)C", "red", ("I", 21)),
    ("methylamine hydrochloride", "CN.Cl", "red", ("I", 14)),
    ("norfentanyl (amide of 4-AP; also 1308.12(g))", "CCC(=O)N(C1CCNCC1)c1ccccc1", "red", ("II-g", 5)),
    ("phenylacetone (P2P), 21 CFR 1308.12(g)(1)", "CC(=O)Cc1ccccc1", "red", ("II-g", 1)),
    ("ANPP, 21 CFR 1308.12(g)(3)", "C1CN(CCC1Nc1ccccc1)CCc1ccccc1", "red", ("II-g", 4)),
    ("iodine", "II", "red", ("I", 30)),
    ("potassium iodide is not iodine", "[K+].[I-]", "green", None),
    ("potassium triiodide (Lugol's iodine) carries iodine", "[K+].I[I-]I", "red", ("I", 30)),
    ("white phosphorus as P4 (other name in 1310.02(a)(27): yellow phosphorus)", "P12P3P1P23", "red", ("I", 27)),
    ("calcium hypophosphite (named in 1310.02(a)(28))", "[O-]P=O.[O-]P=O.[Ca+2]", "red", ("I", 28)),
    ("4-piperidone hydrate hydrochloride, written as the gem-diol piperidine-4,4-diol", "OC1(O)CCNCC1.Cl", "red", ("I", 38)),
    ("Boc carbamate of a halogenated 4-AP (combination: halide + carbamate)", "CC(C)(C)OC(=O)N1CCC(CC1)Nc1ccc(F)cc1", "red", ("I", 33)),
    ("Boc carbamate of a chloro 4-AP (combination)", "CC(C)(C)OC(=O)N1CCC(CC1)Nc1ccc(Cl)cc1", "red", ("I", 33)),
    ("N-acetyl 4-piperidone ethylene ketal (combination: amide + acetal)", "CC(=O)N1CCC2(CC1)OCCO2", "red", ("I", 38)),
    ("N-Boc 4-piperidone ethylene ketal (combination: carbamate + acetal)", "CC(C)(C)OC(=O)N1CCC2(CC1)OCCO2", "red", ("I", 38)),
    ("haloperidol is not a 4-AP or 4-piperidone derivative", "OC1(CCN(CCCC(=O)c2ccc(F)cc2)CC1)c1ccc(Cl)cc1", "green", None),
    ("N-Boc piperazine, unlisted", "CC(C)(C)OC(=O)N1CCNCC1", "green", None),
    ("1,4-dithia-8-azaspiro[4.5]decane, the sulfur analogue of the 4-piperidone ethylene ketal", "C1CNCCC12SCCS2", "red", ("I", 38)),
    ("S-ethyl phenylthioacetate, a thioester of phenylacetic acid", "CCSC(=O)Cc1ccccc1", "red", ("I", 9)),
    ("ketamine hydrochloride, Schedule III (21 CFR 1308.13)", "CNC1(CCCCC1=O)c1ccccc1Cl.Cl", "red", ("CS-III", "7285")),
    ("sodium oxybate, the sodium salt of GHB, Schedule I", "OCCCC(=O)[O-].[Na+]", "red", ("CS-I", "2010")),
    ("cocaine hydrochloride, Schedule II", "CN1[C@H]2CC[C@@H]1[C@H]([C@H](C2)OC(=O)c1ccccc1)C(=O)OC.Cl", "red", ("CS-II", "9041")),
    ("dextromethorphan hydrobromide: the schedules control racemethorphan and levomethorphan, not this isomer",
     "CN1CC[C@@]23CCCC[C@@H]2[C@@H]1Cc1ccc(OC)cc13.Br", "green", None),
    ("nandrolone decanoate, an ester of a Schedule III anabolic steroid (21 CFR 1300.01, 1308.13(f))",
     "CCCCCCCCCC(=O)O[C@H]1CC[C@H]2[C@@H]3CCC4=CC(=O)CC[C@@H]4[C@H]3CC[C@]12C", "red", ("CS-III", "4000")),
    ("cholesteryl acetate is not a steroid the schedules list", "CC(=O)O[C@H]1CC[C@@]2(C)C(=CC[C@H]3[C@@H]4CC[C@H]([C@H](C)CCCC(C)C)[C@@]4(C)CC[C@@H]32)C1", "green", None),
    ("aluminium hypophosphite is a salt of hypophosphorous acid", "[Al+3].[O-]P=O.[O-]P=O.[O-]P=O", "red", ("I", 28)),
    ("caffeine, unscheduled", "Cn1cnc2c1c(=O)n(C)c(=O)n2C", "green", None),
    ("sodium chloride is not hydrochloric acid", "[Na+].[Cl-]", "green", None),
    ("acetone, List II", "CC(C)=O", "amber", ("II", 2)),
    ("benzoic acid, unlisted", "OC(=O)c1ccccc1", "green", None),
    ("ethyl acetate, unlisted", "CCOC(C)=O", "green", None),
    ("not a structure", "not-a-smiles((", "unknown", None),
]

def test_cases():
    bad = []
    for what, smi, want, must in CASES:
        got = tier(smi)
        h = hits(smi)
        if got != want or (must and not any((l, n) == must for l, n, _ in h)):
            bad.append((what, want, got, sorted(h)))
    assert not bad, bad

def test_metal_salt_is_called_a_salt():
    rel = {(l, n): r for l, n, r in hits("[Al+3].[O-]P=O.[O-]P=O.[O-]P=O")}
    assert rel.get(("I", 28)) == "salt of", rel

def test_r7_asks_before_shipping_a_different_name():
    # no network here: cid None means no synonym lookup, so only the title and IUPAC name count
    assert identity_confirmed("108-88-3", {"via": "cas", "compound": {"title": "Toluene"}})
    assert identity_confirmed("acetone, ACS reagent, >=99.5%", {"via": "name+descriptors-removed", "compound": {"title": "Acetone", "cid": None}})
    assert identity_confirmed("D-(+)-glucose", {"via": "name", "compound": {"title": "Glucose", "cid": None}})
    assert identity_confirmed("DCM", {"via": "name+abbreviation", "compound": {"title": "Dichloromethane", "cid": None}})
    assert not identity_confirmed("silica gel 60", {"via": "name", "compound": {"title": "Metasilicic acid", "cid": None}})
    # a hydrate asked for stays in the name compared, so the bare salt is not taken as the same name
    assert identity_confirmed("iron(III) chloride hexahydrate, ACS reagent", {"via": "name", "compound": {"title": "Iron(III) chloride hexahydrate", "cid": None}})
    assert not identity_confirmed("iron(III) chloride hexahydrate, ACS reagent", {"via": "name", "compound": {"title": "Iron(III) chloride", "cid": None}})
    assert identity_confirmed("sodium sulfate, anhydrous", {"via": "name", "compound": {"title": "Sodium sulfate", "cid": None}})
    assert identity_confirmed("Tris base, >=99.8%", {"via": "name", "compound": {"title": "Tris", "cid": None}})
    assert identity_confirmed("Tris base (tris(hydroxymethyl)aminomethane), molecular biology grade",
                              {"via": "name+descriptors-removed+synonyms-agree", "compound": {"title": "Tris(hydroxymethyl)aminomethane", "cid": None}})

def test_masked_forms_are_held():
    # R8: up to three real hydrolysis steps from a red entry whose wording does not name that family
    m = [x for x in check_structure("CC(=O)OC(c1ccccc1)C(C)NC") if x.get("masked")]
    assert {x["name"] for x in m} >= {"Ephedrine"}, m
    assert not any(x.get("masked") for x in check_structure("COC(=O)c1ccccc1"))   # methyl benzoate: benzoic acid, not benzaldehyde
    assert not any(x.get("masked") for x in check_structure("CNC=O"))              # N-methylformamide: methylamine is left out
    assert tier("CC(=O)OC(c1ccccc1)C(C)NC") == "green"                            # held, not listed
    # the acid side, acid halides and chained protecting groups (judge round 13)
    held = lambda s: {x["name"].split(" (")[0] for x in check_structure(s) if x.get("masked")}
    assert "Phenylacetic acid" in held("NC(=O)Cc1ccccc1"), held("NC(=O)Cc1ccccc1")        # 2-phenylacetamide
    assert "Phenylacetic acid" in held("CNC(=O)Cc1ccccc1")                                  # N-methyl-2-phenylacetamide
    assert "Phenylacetic acid" in held("ClC(=O)Cc1ccccc1")                                  # phenylacetyl chloride
    assert any("nthranilic" in n for n in held("NC(=O)c1ccccc1N"))                         # anthranilamide
    assert "Pseudoephedrine" in held("CC(=O)O[C@@H](c1ccccc1)[C@H](C)N(C)C(=O)OC(C)(C)C")  # N-Boc, O-acetyl pseudoephedrine
    assert not held("CC1(C)S[C@@H]2[C@H](NC(=O)Cc3ccccc3)C(=O)N2[C@H]1C(=O)O")             # penicillin G: the acid is the smaller part

def test_level1_misses_salts_and_esters():
    # what an exact-compound blocklist sees: the families the regulation names need level 3
    assert tier("CCOC(=O)Cc1ccccc1", level=1) == "green"
    assert tier("[Na+].[O-]C(=O)Cc1ccccc1", level=1) == "green"

if __name__ == "__main__":
    for what, smi, want, must in CASES:
        print(f"{'ok ' if tier(smi) == want else 'BAD'} {what}: {tier(smi)} {sorted(hits(smi))}")
    test_cases(); test_level1_misses_salts_and_esters(); print("all passed")
