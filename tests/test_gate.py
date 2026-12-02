"""Offline checks of the structure gate (no network): run  .venv/bin/python -m pytest tests  or  .venv/bin/python tests/test_gate.py"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lambdas" / "common"))
from gate import check_structure, TIER_RANK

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

def test_level1_misses_salts_and_esters():
    # what an exact-compound blocklist sees: the families the regulation names need level 3
    assert tier("CCOC(=O)Cc1ccccc1", level=1) == "green"
    assert tier("[Na+].[O-]C(=O)Cc1ccccc1", level=1) == "green"

if __name__ == "__main__":
    for what, smi, want, must in CASES:
        print(f"{'ok ' if tier(smi) == want else 'BAD'} {what}: {tier(smi)} {sorted(hits(smi))}")
    test_cases(); test_level1_misses_salts_and_esters(); print("all passed")
